"""Output plan, conflict, cancellation, and rollback checks in disposable roots."""

import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import output_jobs
from output_jobs import OutputError, OutputJobs, generated_entries, validate_entries
from service import LibraryService


def workspace():
    return {"projects": {"Demo.yaml": "- file: result.txt\n  template: source.txt\n"},
            "files": {"source.txt": "Result: {mp.py: 2 + 3}", "nested/a.txt": "Alpha", "nested/b.txt": "Beta"},
            "binaryFiles": {"nested/image.png": base64.b64encode(b"\x89PNG\0\xff").decode()},
            "folders": ["nested", "nested/empty"], "projectFolders": []}


def request():
    source = workspace()
    return {"revision": 1, "yaml": source["projects"]["Demo.yaml"], "title": "Sample",
            "tokens": {}, "files": source["files"], "projects": source["projects"], "binaryFiles": source["binaryFiles"]}


class OutputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="makeproject-output-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "lab"
        self.root.mkdir()
        self.destination = self.base / "output"
        self.destination.mkdir()
        self.jobs = OutputJobs(self.root)
        self.addCleanup(self.jobs.close)

    def wait(self, job, states=("review", "complete", "cancelled", "error"), timeout=5):
        identifier = job["jobId"] if isinstance(job, dict) else job
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self.jobs.status(identifier)
            if status["state"] in states:
                return status
            time.sleep(0.005)
        self.fail(f"Timed out: {self.jobs.status(identifier)}")

    def start(self, *, selected=None, source=None):
        payload = {"request": source or request(), "destination": str(self.destination)}
        if selected is not None:
            payload["selectedPath"] = selected
        return self.wait(self.jobs.start(payload))

    def export(self, path="nested", collection="files", source=None):
        return self.wait(self.jobs.start({"workspace": source or workspace(), "collection": collection,
                                         "path": path, "destination": str(self.destination)}, raw=True))

    def commit(self, job, choices=None):
        response = self.jobs.commit(job["jobId"], choices or {})
        return self.wait(response, ("complete", "cancelled", "error"))

    def test_inline_python_generation_and_explicit_commit(self):
        job = self.start()
        self.assertEqual(job["state"], "review", job)
        self.assertEqual(job["conflicts"], [])
        self.assertEqual(list(self.destination.iterdir()), [])
        finished = self.commit(job)
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual(finished["files"], ["result.txt"])
        self.assertEqual((self.destination / "result.txt").read_text(), "Result: 5")
        self.assertEqual(finished["progress"], {"completed": 1, "total": 1})

    def test_review_uses_frozen_output_and_does_not_render_twice(self):
        tree = [{"name": "random.txt", "kind": "file", "content": "once"}]
        with patch.object(output_jobs, "render", return_value=tree) as render:
            job = self.start()
            tree[0]["content"] = "twice"
            finished = self.commit(job)
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual(render.call_count, 1)
        self.assertEqual((self.destination / "random.txt").read_text(), "once")

    def test_raw_nested_export_preserves_binary_and_empty_folders(self):
        job = self.export()
        finished = self.commit(job)
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual((self.destination / "nested/a.txt").read_text(), "Alpha")
        self.assertEqual((self.destination / "nested/image.png").read_bytes(), b"\x89PNG\0\xff")
        self.assertTrue((self.destination / "nested/empty").is_dir())

    def test_raw_single_export_drops_parent_and_does_not_expand_tokens(self):
        self.assertEqual(self.commit(self.export("source.txt"))["state"], "complete")
        self.assertEqual((self.destination / "source.txt").read_text(), "Result: {mp.py: 2 + 3}")
        self.assertEqual(self.commit(self.export("nested/a.txt"))["state"], "complete")
        self.assertTrue((self.destination / "a.txt").is_file())
        self.assertFalse((self.destination / "nested").exists())

    def test_raw_project_export_preserves_yaml(self):
        finished = self.commit(self.export("Demo.yaml", "projects"))
        self.assertEqual(finished["files"], ["Demo.yaml"])
        self.assertEqual((self.destination / "Demo.yaml").read_text(), workspace()["projects"]["Demo.yaml"])

    def test_selected_generated_folder_and_file_keep_basename(self):
        source = request()
        source["yaml"] = "- Outer:\n  - Inner:\n    - file: chosen.txt\n      content: selected\n  - file: omitted.txt\n    content: omitted\n"
        job = self.start(selected="Outer/Inner", source=source)
        finished = self.commit(job)
        self.assertEqual(finished["files"], ["Inner/chosen.txt"])
        self.assertEqual((self.destination / "Inner/chosen.txt").read_text(), "selected")
        job = self.start(selected="Outer/Inner/chosen.txt", source=source)
        self.assertEqual(self.commit(job)["files"], ["chosen.txt"])

    def test_missing_selected_item_returns_error_without_output(self):
        job = self.start(selected="missing.txt")
        self.assertEqual(job["state"], "error")
        self.assertEqual(job["error"]["code"], "NOT_FOUND")
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_folder_merge_and_overwrite_skip_keep_both_choices(self):
        target = self.destination / "nested"
        target.mkdir()
        (target / "a.txt").write_text("existing a")
        (target / "b.txt").write_text("existing b")
        (target / "image.png").write_bytes(b"old binary")
        (target / "unrelated.txt").write_text("unrelated")
        job = self.export()
        self.assertEqual(len(job["conflicts"]), 3)
        finished = self.commit(job, {"nested/a.txt": "overwrite", "nested/b.txt": "skip", "nested/image.png": "keep-both"})
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual((target / "a.txt").read_text(), "Alpha")
        self.assertEqual((target / "b.txt").read_text(), "existing b")
        self.assertEqual((target / "image.png").read_bytes(), b"old binary")
        self.assertEqual((target / "image (2).png").read_bytes(), b"\x89PNG\0\xff")
        self.assertEqual((target / "unrelated.txt").read_text(), "unrelated")

    def test_keep_both_reserves_later_generated_names(self):
        (self.destination / "a.txt").write_text("existing")
        source = workspace()
        source["files"] = {"nested/a.txt": "one", "nested/a (2).txt": "two"}
        source["binaryFiles"] = {}
        source["folders"] = ["nested"]
        (self.destination / "nested").mkdir()
        (self.destination / "nested/a.txt").write_text("existing")
        finished = self.commit(self.export(source=source), {"nested/a.txt": "keep-both"})
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual((self.destination / "nested/a (2).txt").read_text(), "two")
        self.assertEqual((self.destination / "nested/a (3).txt").read_text(), "one")

    def test_folder_over_file_keep_both_and_no_overwrite(self):
        (self.destination / "nested").write_text("keep me")
        job = self.export()
        self.assertEqual(job["conflicts"], [{"path": "nested", "existingKind": "file", "incomingKind": "folder", "canOverwrite": False}])
        with self.assertRaises(OutputError):
            self.jobs.commit(job["jobId"], {"nested": "overwrite"})
        finished = self.commit(job, {"nested": "keep-both"})
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual((self.destination / "nested").read_text(), "keep me")
        self.assertEqual((self.destination / "nested (2)/a.txt").read_text(), "Alpha")

    def test_file_over_folder_keep_both_and_no_recursive_delete(self):
        (self.destination / "source.txt").mkdir()
        (self.destination / "source.txt/important").write_text("keep")
        job = self.export("source.txt")
        with self.assertRaises(OutputError):
            self.jobs.commit(job["jobId"], {"source.txt": "overwrite"})
        finished = self.commit(job, {"source.txt": "keep-both"})
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual((self.destination / "source.txt/important").read_text(), "keep")
        self.assertTrue((self.destination / "source (2).txt").is_file())

    def test_skipped_folder_skips_all_descendants(self):
        (self.destination / "nested").write_text("keep")
        finished = self.commit(self.export(), {"nested": "skip"})
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual(finished["files"], [])
        self.assertEqual((self.destination / "nested").read_text(), "keep")

    def test_conflicts_require_all_and_only_explicit_choices(self):
        (self.destination / "source.txt").write_text("keep")
        job = self.export("source.txt")
        for choices in ({}, {"unknown": "overwrite"}, {"source.txt": "invalid"}):
            with self.assertRaises(OutputError):
                self.jobs.commit(job["jobId"], choices)
        self.assertEqual(self.jobs.status(job["jobId"])["state"], "review")
        self.assertEqual((self.destination / "source.txt").read_text(), "keep")

    def test_external_edit_after_review_prevents_any_output(self):
        path = self.destination / "source.txt"
        path.write_text("original")
        job = self.export("source.txt")
        path.write_text("external edit")
        finished = self.commit(job, {"source.txt": "overwrite"})
        self.assertEqual(finished["error"]["code"], "DESTINATION_CHANGED")
        self.assertEqual(path.read_text(), "external edit")

    def test_new_collision_after_review_prevents_any_output(self):
        job = self.export("source.txt")
        (self.destination / "source.txt").write_text("external")
        finished = self.commit(job)
        self.assertEqual(finished["error"]["code"], "DESTINATION_CHANGED")
        self.assertEqual((self.destination / "source.txt").read_text(), "external")

    def test_case_and_unicode_existing_names_are_conflicts(self):
        source = workspace()
        source["files"]["Café.txt"] = "new"
        (self.destination / "Cafe\u0301.TXT").write_text("old")
        job = self.export("Café.txt", source=source)
        self.assertEqual(job["conflicts"][0]["path"], "Café.txt")
        finished = self.commit(job, {"Café.txt": "overwrite"})
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual((self.destination / "Cafe\u0301.TXT").read_text(), "new")
        self.assertEqual(len([path for path in self.destination.iterdir() if not path.name.startswith(".")]), 1)

    def test_existing_case_variant_folder_merges_without_duplicate(self):
        (self.destination / "NESTED").mkdir()
        finished = self.commit(self.export())
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual((self.destination / "NESTED/a.txt").read_text(), "Alpha")

    def test_symlink_descendant_rejected_without_following_it(self):
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        (self.destination / "nested").symlink_to(elsewhere, target_is_directory=True)
        job = self.export()
        self.assertEqual(job["state"], "error", job)
        self.assertEqual(job["error"]["code"], "UNSAFE_PATH")
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_destination_in_library_and_symlink_root_rejected(self):
        with self.assertRaises(OutputError):
            self.jobs.start({"request": request(), "destination": str(self.root)})
        link = self.base / "alias"
        link.symlink_to(self.destination, target_is_directory=True)
        with self.assertRaises(OutputError):
            self.jobs.start({"request": request(), "destination": str(link)})

    def test_replaced_destination_is_not_written(self):
        job = self.export("source.txt")
        self.destination.rename(self.base / "moved")
        self.destination.mkdir()
        finished = self.commit(job)
        self.assertEqual(finished["error"]["code"], "DESTINATION_CHANGED")
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_partial_write_failure_restores_overwritten_original(self):
        (self.destination / "nested").mkdir()
        original = self.destination / "nested/a.txt"
        original.write_text("original a")
        job = self.export()
        real_link = os.link
        def fail_later(source, target, **kwargs):
            if source == "new-4":
                raise OSError("simulated disk failure")
            return real_link(source, target, **kwargs)
        with patch.object(output_jobs.os, "link", side_effect=fail_later):
            finished = self.commit(job, {"nested/a.txt": "overwrite"})
        self.assertEqual(finished["state"], "error", finished)
        self.assertEqual(original.read_text(), "original a")
        self.assertFalse((self.destination / "nested/b.txt").exists())
        self.assertFalse((self.destination / "nested/empty").exists())

    def test_rollback_preserves_external_edit_and_retains_original_backup(self):
        (self.destination / "nested").mkdir()
        original = self.destination / "nested/a.txt"
        original.write_text("original a")
        job = self.export()
        real_link = os.link
        def edit_then_fail(source, target, **kwargs):
            if source == "new-4":
                original.write_text("external changed generated file")
                raise OSError("simulated failure")
            return real_link(source, target, **kwargs)
        with patch.object(output_jobs.os, "link", side_effect=edit_then_fail):
            finished = self.commit(job, {"nested/a.txt": "overwrite"})
        self.assertEqual(finished["error"]["code"], "RECOVERY_REQUIRED", finished)
        self.assertEqual(original.read_text(), "external changed generated file")
        backups = list(self.destination.glob(".makeproject-output-*/original-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), "original a")
        recovery = [json.loads(line) for line in (backups[0].parent / "recovery.jsonl").read_text().splitlines()]
        self.assertTrue(any(item.get("original") == backups[0].name and item.get("path") == "nested/a.txt" for item in recovery))

    def test_arrival_after_backup_is_preserved_and_original_retained(self):
        path = self.destination / "source.txt"
        path.write_text("original")
        job = self.export("source.txt")
        real_link = os.link
        def external_arrival(source, target, **kwargs):
            if source == "new-0":
                path.write_text("external arrival")
            return real_link(source, target, **kwargs)
        with patch.object(output_jobs.os, "link", side_effect=external_arrival):
            finished = self.commit(job, {"source.txt": "overwrite"})
        self.assertEqual(finished["error"]["code"], "RECOVERY_REQUIRED", finished)
        self.assertEqual(path.read_text(), "external arrival")
        self.assertEqual(next(self.destination.glob(".makeproject-output-*/original-*" )).read_text(), "original")

    def test_cancel_review_cleans_snapshot_without_writing(self):
        job = self.export()
        self.assertTrue(list(self.root.glob(".output-*")))
        cancelled = self.jobs.cancel(job["jobId"])
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertEqual(list(self.root.glob(".output-*")), [])
        self.assertEqual(list(self.destination.iterdir()), [])
        with self.assertRaises(OutputError):
            self.jobs.commit(job["jobId"], {})

    def test_cancel_slow_render_leaves_service_responsive(self):
        service = LibraryService(self.root, self.base / "production")
        self.addCleanup(service.close)
        source = request()
        source["files"]["source.txt"] = "{mp.py: __import__('time').sleep(20)}"
        job = service.handle({"version": 1, "action": "generation_start", "request": source, "destination": str(self.destination)})
        time.sleep(0.15)
        started = time.monotonic()
        loaded = service.handle({"version": 1, "action": "load", "seed": workspace()})
        self.assertIn("revision", loaded)
        self.assertLess(time.monotonic() - started, 1)
        service.handle({"version": 1, "action": "output_cancel", "jobId": job["jobId"]})
        for _ in range(200):
            status = service.handle({"version": 1, "action": "output_status", "jobId": job["jobId"]})
            if status["state"] == "cancelled":
                break
            time.sleep(0.005)
        self.assertEqual(status["state"], "cancelled", status)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_cancel_mid_publish_rolls_back_created_and_overwritten_files(self):
        (self.destination / "nested").mkdir()
        path = self.destination / "nested/a.txt"
        path.write_text("original")
        job = self.export()
        real_link = os.link
        def cancel_after_one(source, target, **kwargs):
            result = real_link(source, target, **kwargs)
            if source == "new-1":
                self.jobs.cancel(job["jobId"])
            return result
        with patch.object(output_jobs.os, "link", side_effect=cancel_after_one):
            finished = self.commit(job, {"nested/a.txt": "overwrite"})
        self.assertEqual(finished["state"], "cancelled", finished)
        self.assertEqual(path.read_text(), "original")
        self.assertFalse((self.destination / "nested/b.txt").exists())

    def test_error_retains_template_source_location(self):
        source = request()
        source["files"]["source.txt"] = "{mp.py: 1 / 0}"
        job = self.start(source=source)
        self.assertEqual(job["state"], "error", job)
        self.assertEqual(job["error"]["template_name"], "source.txt")
        self.assertEqual(job["error"]["template_line"], 1)

    def test_render_timeout_does_not_write_files(self):
        source = request()
        source["files"]["source.txt"] = "{mp.py: __import__('time').sleep(20)}"
        with patch.object(output_jobs, "TIMEOUT_SECONDS", 0.1):
            job = self.start(source=source)
        self.assertEqual(job["error"]["code"], "TIMEOUT", job)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_pending_job_cap_and_close_cleanup(self):
        jobs = [self.export("source.txt") for _ in range(4)]
        with self.assertRaises(OutputError) as caught:
            self.export("source.txt")
        self.assertEqual(caught.exception.code, "BUSY")
        self.jobs.close()
        self.assertTrue(all(self.jobs.status(job["jobId"])["state"] == "cancelled" for job in jobs))
        self.assertEqual(list(self.root.glob(".output-*")), [])

    def test_invalid_generated_paths_and_duplicate_names_rejected(self):
        for tree in ([{"name": "../escape", "kind": "file"}],
                     [{"name": "A", "kind": "file"}, {"name": "a", "kind": "file"}],
                     [{"name": "Café", "kind": "file"}, {"name": "Cafe\u0301", "kind": "file"}]):
            with self.assertRaises(ValueError):
                validate_entries(generated_entries(tree))

    def test_export_through_ancestor_cannot_enter_library_storage(self):
        sentinel = self.root / "settings.json"
        sentinel.write_text("preserved")
        source = workspace()
        source["files"] = {"lab/settings.json": "must not overwrite"}
        source["binaryFiles"] = {}
        source["folders"] = ["lab"]
        job = self.wait(self.jobs.start({"workspace": source, "collection": "files", "path": "lab",
                                         "destination": str(self.base)}, raw=True))
        self.assertEqual(job["state"], "error", job)
        self.assertEqual(job["error"]["code"], "UNSAFE_PATH")
        self.assertEqual(sentinel.read_text(), "preserved")

    def test_publication_does_not_adopt_immediate_external_modification(self):
        (self.destination / "source.txt").write_text("approved original")
        job = self.export("source.txt")
        real_link = os.link
        path = self.destination / "source.txt"
        def modify_after_link(source, target, **kwargs):
            result = real_link(source, target, **kwargs)
            if source == "new-0":
                path.write_text("external change after publication")
            return result
        with patch.object(output_jobs.os, "link", side_effect=modify_after_link):
            finished = self.commit(job, {"source.txt": "overwrite"})
        self.assertEqual(finished["error"]["code"], "RECOVERY_REQUIRED", finished)
        self.assertEqual(path.read_text(), "external change after publication")
        self.assertEqual(next(self.destination.glob(".makeproject-output-*/original-*")).read_text(), "approved original")

    def test_replaced_merged_parent_is_not_used_for_child_writes(self):
        (self.destination / "nested").mkdir()
        job = self.export()
        real_inspect = output_jobs.inspect_entries
        def replace_after_preflight(descriptor, entries):
            plan = real_inspect(descriptor, entries)
            (self.destination / "nested").rename(self.destination / "moved")
            (self.destination / "nested").mkdir()
            return plan
        with patch.object(output_jobs, "inspect_entries", side_effect=replace_after_preflight):
            finished = self.commit(job)
        self.assertEqual(finished["state"], "error", finished)
        self.assertEqual(finished["error"]["code"], "DESTINATION_CHANGED")
        self.assertEqual(list((self.destination / "nested").iterdir()), [])

    def test_rollback_restores_external_arrival_between_inspect_and_move(self):
        job = self.export()
        path = self.destination / "nested/a.txt"
        real_link, real_rename = os.link, os.rename
        def fail_last(source, target, **kwargs):
            if source == "new-4":
                raise OSError("trigger rollback")
            return real_link(source, target, **kwargs)
        def replace_before_move(source, target, **kwargs):
            if source == "a.txt" and target.startswith("rollback-"):
                path.write_text("external arrival during rollback")
            return real_rename(source, target, **kwargs)
        with patch.object(output_jobs.os, "link", side_effect=fail_last), patch.object(output_jobs.os, "rename", side_effect=replace_before_move):
            finished = self.commit(job)
        self.assertEqual(finished["state"], "error", finished)
        self.assertEqual(path.read_text(), "external arrival during rollback")

    def test_orphan_review_jobs_expire_and_release_capacity(self):
        jobs = [self.export("source.txt") for _ in range(4)]
        with self.jobs.lock:
            for job in self.jobs.jobs.values():
                job["lastAccess"] -= 1000
        next_job = self.export("source.txt")
        self.assertEqual(next_job["state"], "review")
        self.assertTrue(all(self.jobs.status(job["jobId"])["state"] == "cancelled" for job in jobs))
        self.assertEqual(len(list(self.root.glob(".output-*"))), 1)

    def test_restart_cleans_only_marked_dead_process_snapshots(self):
        dead = self.root / ".output-dead"
        dead.mkdir()
        (dead / "owner.json").write_text(json.dumps({"pid": 99999999, "purpose": "makeproject-output-snapshot-v1"}))
        unknown = self.root / ".output-unknown"
        unknown.mkdir()
        live = self.root / ".output-live"
        live.mkdir()
        (live / "owner.json").write_text(json.dumps({"pid": os.getpid(), "purpose": "makeproject-output-snapshot-v1"}))
        another = OutputJobs(self.root)
        another.close()
        self.assertFalse(dead.exists())
        self.assertTrue(unknown.exists())
        self.assertTrue(live.exists())

    def test_service_eof_cancels_render_and_exits_promptly(self):
        environment = {**os.environ, "MAKEPROJECT_LAB_DATA_DIR": str(self.root)}
        process = subprocess.Popen([sys.executable, "-u", str(Path(__file__).with_name("worker.py")), "--service"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, env=environment)
        self.addCleanup(lambda: process.kill() if process.poll() is None else None)
        source = request()
        source["files"]["source.txt"] = "{mp.py: __import__('time').sleep(20)}"
        payload = {"version": 1, "action": "generation_start", "request": source, "destination": str(self.destination)}
        process.stdin.write(json.dumps(payload) + "\n")
        process.stdin.flush()
        response = json.loads(process.stdout.readline())
        self.assertTrue(response["ok"])
        time.sleep(0.1)
        process.stdin.close()
        self.assertEqual(process.wait(timeout=2), 0)
        process.stdout.close()
        process.stderr.close()
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_long_existing_filename_can_be_overwritten(self):
        filename = "a" * 245 + ".txt"
        (self.destination / filename).write_text("old")
        source = workspace()
        source["files"][filename] = "new"
        finished = self.commit(self.export(filename, source=source), {filename: "overwrite"})
        self.assertEqual(finished["state"], "complete", finished)
        self.assertEqual((self.destination / filename).read_text(), "new")


if __name__ == "__main__":
    unittest.main()
