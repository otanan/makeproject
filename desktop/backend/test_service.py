"""Filesystem/engine migration checks. Every persistent root is disposable."""

import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from engine_adapter import preview, validate_workspace
from service import LibraryService, ServiceError, generate, render_generation
import service


def workspace():
    return {
        "projects": {"nested/Demo.yaml": '- file: result.txt\n  template: nested/source.txt\n'},
        "files": {"nested/source.txt": "Hello {mp:title}: {mp.py: 2 + 3}"},
        "binaryFiles": {"image.png": base64.b64encode(b"\x89PNG\r\n\0\xff").decode()},
        "folders": ["empty", "nested"], "projectFolders": ["nested", "empty"],
    }


def request():
    sample = workspace()
    return {"revision": 1, "yaml": sample["projects"]["nested/Demo.yaml"],
            "title": "Sample", "tokens": {}, "files": sample["files"],
            "projects": sample["projects"], "binaryFiles": sample["binaryFiles"]}


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="makeproject-service-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "lab"
        self.production = self.base / "original"
        self.service = LibraryService(self.root, self.production)
        self.snapshot = self.call("load", seed=workspace())

    def call(self, action, **values):
        return self.service.handle({"version": 1, "action": action, **values})

    def test_save_restart_binary_empty_folders_and_permissions(self):
        path = self.root / "library/files/nested/source.txt"
        path.chmod(0o640)
        updated = deepcopy(self.snapshot["workspace"])
        updated["files"]["nested/source.txt"] = "Updated"
        saved = self.call("save", workspace=updated, expectedRevision=self.snapshot["revision"])
        reopened = LibraryService(self.root, self.production).handle({"version": 1, "action": "load"})
        self.assertEqual(reopened["workspace"], updated)
        self.assertEqual(reopened["revision"], saved["revision"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertTrue((self.root / "library/files/empty").is_dir())
        self.assertEqual((self.root / "library/files/image.png").read_bytes(), b"\x89PNG\r\n\0\xff")

    def test_session_restores_unsaved_drafts_without_changing_templates(self):
        state = {"workspace": workspace(), "project": "nested/Demo.yaml", "title": "Draft title"}
        state["workspace"]["files"]["nested/source.txt"] = "Unsaved"
        self.call("session", state=state)
        reopened = self.call("load")
        self.assertEqual(reopened["session"], state)
        self.assertEqual(reopened["workspace"]["files"]["nested/source.txt"], "Hello {mp:title}: {mp.py: 2 + 3}")
        self.assertEqual(reopened["revision"], self.snapshot["revision"])

    def test_external_edit_conflict_preserves_both_sources(self):
        path = self.root / "library/files/nested/source.txt"
        path.write_text("External edit")
        updated = deepcopy(self.snapshot["workspace"])
        updated["files"]["nested/source.txt"] = "Editor draft"
        with self.assertRaises(ServiceError) as caught:
            self.call("save", workspace=updated, expectedRevision=self.snapshot["revision"])
        self.assertEqual(caught.exception.code, "CONFLICT")
        self.assertEqual(path.read_text(), "External edit")
        self.assertEqual(updated["files"]["nested/source.txt"], "Editor draft")

    def test_staging_failure_leaves_complete_previous_library(self):
        old = self.snapshot["workspace"]
        updated = deepcopy(old)
        updated["files"]["nested/source.txt"] = "new"
        original = service.atomic_write
        def fail(path, value):
            if path.name == "settings.json":
                raise OSError("disk full")
            return original(path, value)
        with patch.object(service, "atomic_write", side_effect=fail), self.assertRaises(OSError):
            self.call("save", workspace=updated, expectedRevision=self.snapshot["revision"])
        self.assertEqual(self.call("load")["workspace"], old)
        self.assertFalse(list(self.root.glob(".stage-*")))

    def test_swap_failure_restores_previous_library(self):
        old = self.snapshot["workspace"]
        updated = deepcopy(old)
        updated["files"]["nested/source.txt"] = "new"
        original = service.os.replace
        def fail(source, destination):
            if Path(source).name.startswith(".stage-") and Path(destination) == self.root / "library":
                raise OSError("swap failed")
            return original(source, destination)
        with patch.object(service.os, "replace", side_effect=fail), self.assertRaises(OSError):
            self.call("save", workspace=updated, expectedRevision=self.snapshot["revision"])
        self.assertEqual(self.call("load")["workspace"], old)

    def test_recover_interrupted_swap(self):
        backup = self.root / ".previous-test"
        stage = self.root / ".stage-test"
        stage.mkdir()
        (self.root / "library").rename(backup)
        (self.root / ".transaction.json").write_text(json.dumps({"stage": stage.name, "backup": backup.name}))
        self.assertEqual(self.call("load")["workspace"], self.snapshot["workspace"])
        self.assertFalse(stage.exists())

    def test_failed_import_archive_keeps_drafts_until_recovery_can_save_them(self):
        state = {"unsaved": "irreplaceable draft"}
        self.call("session", state=state)
        original = service.atomic_write
        def fail(path, value):
            if path.name == "recovered-session.json":
                raise OSError("archive disk failure")
            return original(path, value)
        with patch.object(service, "atomic_write", side_effect=fail):
            with self.assertRaises(OSError):
                self.service._commit(workspace(), self.snapshot["settings"], keep_backup=True)
            self.assertEqual(json.loads(self.service.session_path.read_text()), state)
            with self.assertRaises(OSError):
                self.call("load")
            self.assertEqual(json.loads(self.service.session_path.read_text()), state)
        reopened = self.call("load")
        self.assertIsNone(reopened["session"])
        archives = list((self.root / "backups").glob("*/recovered-session.json"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(json.loads(archives[0].read_text()), state)

    def test_interrupted_import_after_install_archives_drafts_during_recovery(self):
        state = {"unsaved": "survives interruption"}
        self.call("session", state=state)
        with patch.object(self.service, "_archive_session", side_effect=RuntimeError("interrupted after install")):
            with self.assertRaises(RuntimeError):
                self.service._commit(workspace(), self.snapshot["settings"], keep_backup=True)
        self.assertTrue(self.service.journal.exists())
        reopened = self.call("load")
        self.assertIsNone(reopened["session"])
        archived = next((self.root / "backups").glob("*/recovered-session.json"))
        self.assertEqual(json.loads(archived.read_text()), state)

    def test_malformed_recovery_journal_never_removes_parent_or_link_target(self):
        sentinel = self.base / "protected.txt"
        sentinel.write_text("Keep")
        linked = self.root / ".stage-linked"
        linked.symlink_to(self.base, target_is_directory=True)
        for stage in ("..", ".", "../outside", ".stage-linked"):
            with self.subTest(stage=stage):
                self.service.journal.write_text(json.dumps({"stage": stage, "backup": ".previous-test"}))
                with self.assertRaises(ServiceError):
                    self.call("load")
                self.assertEqual(sentinel.read_text(), "Keep")
                self.assertTrue((self.root / "library").is_dir())
        self.service.journal.unlink()
        linked.unlink()

    def test_load_marks_only_the_first_library_seed_as_new(self):
        self.assertTrue(self.snapshot["newlyCreated"])
        self.assertFalse(self.call("load")["newlyCreated"])

    def test_import_remaps_external_roots_and_preserves_originals(self):
        self.production.mkdir()
        projects, files = self.base / "custom-projects", self.base / "custom-files"
        projects.mkdir()
        files.mkdir()
        (projects / "Real.yaml").write_text("- file_template: source.txt")
        (files / "source.txt").write_text("{mp.py: greeting}")
        token_path = self.base / "custom-tokens.yaml"
        token_path.write_text("greeting:\n  type: python\n  value: \"'Welcome'\"\n")
        import yaml
        prefs = {"project_templates_dir": str(projects), "file_templates_dir": str(files),
                 "custom_tokens_path": str(token_path), "python_preamble": "greeting = 'Hello'",
                 "future_setting": {"untouched": True}}
        (self.production / "preferences.yaml").write_text(yaml.safe_dump(prefs))
        self.call("session", state={"draft": "Do not lose this"})
        imported = self.call("import_production")
        self.assertTrue(imported["imported"])
        self.assertIsNone(imported["session"])
        self.assertEqual(imported["settings"]["custom_tokens"]["greeting"]["type"], "python")
        self.assertTrue(list((self.root / "backups").glob("*/recovered-session.json")))
        archive = json.loads((self.root / "library/imported-preferences.json").read_text())
        self.assertEqual(archive["future_setting"], {"untouched": True})
        imported["workspace"]["files"]["source.txt"] = "Lab edit"
        self.call("save", workspace=imported["workspace"], expectedRevision=imported["revision"])
        self.assertEqual((files / "source.txt").read_text(), "{mp.py: greeting}")
        self.assertEqual((self.root / "library/files/source.txt").read_text(), "Lab edit")
        self.assertEqual(yaml.safe_load((self.production / "preferences.yaml").read_text()), prefs)

    def test_library_symlink_is_rejected_without_touching_target(self):
        outside = self.base / "outside.txt"
        outside.write_text("Protected")
        (self.root / "library/files/link.txt").symlink_to(outside)
        with self.assertRaises(ServiceError) as caught:
            self.call("load")
        self.assertEqual(caught.exception.code, "UNSAFE_PATH")
        self.assertEqual(outside.read_text(), "Protected")

    def test_invalid_workspace_cannot_escape_or_collide(self):
        for name in ("../escape.txt", "/absolute.txt", "folder/../escape.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_workspace({"files": {name: "no"}})
        for files in ({"A.txt": "a", "a.txt": "b"}, {"a": "a", "a/b": "b"}):
            with self.assertRaises(ValueError):
                validate_workspace({"files": files})

    def test_validate_normalizes_without_mutating_disk_or_running_recovery(self):
        before = {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        candidate = workspace()
        candidate["folders"] = ["nested", "empty", "nested"]
        with patch.object(self.service, "locked", side_effect=AssertionError("validation must not recover or lock")):
            result = self.call("validate", workspace=candidate)
            with self.assertRaises(ValueError):
                self.call("validate", workspace={"files": {"bad:name.txt": "invalid"}})
            with self.assertRaises(ValueError):
                self.call("validate", workspace={"files": {"A.txt": "first", "a.txt": "collision"}})
        self.assertEqual(result["folders"], ["empty", "nested"])
        self.assertEqual(candidate["folders"], ["nested", "empty", "nested"])
        after = {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(after, before)

    def test_load_never_reseeds_an_existing_library(self):
        self.assertEqual(self.call("load", seed={"projects": {}, "files": {"replace.txt": "no"}, "folders": []})["workspace"], self.snapshot["workspace"])


class RenderingTests(unittest.TestCase):
    def test_metadata_defaults_python_settings_custom_tokens_and_include(self):
        data = request()
        data["yaml"] = "# ---\n# description: Real metadata\n# fields:\n#   - token: venue\n#     label: Location\n#     default: Conference\n# ---\n- project_template: nested/Included\n"
        data["projects"]["nested/Included.yaml"] = "- file_template: nested/source.txt"
        data["files"]["nested/source.txt"] = "{mp:venue}: {mp.py: helper(6)} {mp:answer}"
        data["settings"] = {"python_preamble": "def helper(n): return n * 7", "python_interpreter": "", "custom_tokens": {"answer": {"type": "python", "value": "40 + 2"}}}
        result = preview(data)
        self.assertNotIn("error", result)
        self.assertEqual(result["tree"][0]["content"], "Conference: 42 42")
        self.assertEqual(result["fields"][0]["label"], "Location")
        self.assertEqual(result["description"], "Real metadata")

    def test_removed_folder_is_not_left_in_next_preview(self):
        data = request()
        data["yaml"] = "- folder_template: old"
        data["files"] = {"old/source.txt": "content"}
        self.assertNotIn("warning", preview(data))
        data["files"] = {}
        self.assertIn("warning", preview(data))

    def test_preview_switches_between_file_and_folder_paths(self):
        data = request()
        data["yaml"] = "- file_template: a/b.txt"
        data["files"] = {"a/b.txt": "first"}
        data["binaryFiles"] = {}
        self.assertEqual(preview(data)["tree"][0]["content"], "first")
        data["yaml"] = "- file_template: a"
        data["files"] = {"a": "next"}
        self.assertEqual(preview(data)["tree"][0]["content"], "next")
        data["yaml"] = "- file_template: a/b.txt"
        data["files"] = {"a/b.txt": "again"}
        self.assertEqual(preview(data)["tree"][0]["content"], "again")

    def test_fields_survive_broken_inline_python(self):
        data = request()
        data["yaml"] = "# ---\n# fields:\n# - token: email\n#   label: Email\n# ---\n" + data["yaml"]
        data["files"]["nested/source.txt"] = "{mp.py: 1 / 0}"
        result = preview(data)
        self.assertEqual(result["fields"][0]["token"], "email")
        self.assertEqual(result["error"]["template_name"], "nested/source.txt")
        self.assertEqual(result["error"]["template_line"], 1)

    def test_missing_template_is_warning_in_preview_error_for_generation(self):
        data = request()
        data["files"] = {}
        self.assertIn("warning", preview(data))
        with self.assertRaises(ServiceError) as caught:
            render_generation(data)
        self.assertEqual(caught.exception.code, "TEMPLATE_ERROR")

    def test_generate_matches_preview_text_and_binary_bytes(self):
        data = request()
        data["yaml"] += "- file_template: image.png\n- empty: []\n"
        rendered = preview(data)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory).resolve()
            result = generate(data, str(target), target / "unrelated-lab")
            self.assertEqual(set(result["files"]), {"result.txt", "image.png"})
            self.assertEqual((target / "result.txt").read_text(), rendered["tree"][0]["content"])
            self.assertEqual((target / "image.png").read_bytes(), b"\x89PNG\r\n\0\xff")
            self.assertTrue((target / "empty").is_dir())

    def test_generated_path_forms_match_original_engine(self):
        from makeproject.template_engine import build_file_tree, build_token_context, generate_project, parse_yaml
        data = request()
        data["yaml"] = '- file: src/main.py\n  content: flat\n- folder: actual\n  contents:\n    - file: main.py\n      content: nested\n'
        parsed, error = parse_yaml(data["yaml"])
        self.assertIsNone(error)
        original_tree = build_file_tree(parsed, build_token_context(parsed, "Sample"))
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            original, migrated = base / "original", base / "migrated"
            original.mkdir()
            migrated.mkdir()
            success, message = generate_project(original_tree, original)
            self.assertTrue(success, message)
            result = generate(data, str(migrated), base / "lab")
            expected = {path.relative_to(original).as_posix(): path.read_bytes() for path in original.rglob("*") if path.is_file()}
            actual = {path.relative_to(migrated).as_posix(): path.read_bytes() for path in migrated.rglob("*") if path.is_file()}
            self.assertEqual(actual, expected)
            self.assertEqual(set(result["files"]), {"src_main.py", "actual/main.py"})

    def test_generation_existing_output_rejects_before_any_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory).resolve()
            (target / "result.txt").write_text("Existing")
            with self.assertRaises(ServiceError) as caught:
                generate(request(), str(target), target / "unrelated-lab")
            self.assertEqual(caught.exception.code, "FILE_EXISTS")
            self.assertEqual((target / "result.txt").read_text(), "Existing")
            self.assertEqual(sorted(path.name for path in target.iterdir()), ["result.txt"])

    def test_publish_failure_rolls_back_new_files(self):
        data = request()
        data["yaml"] += "- file: second.txt\n  content: second\n"
        original = service.os.link
        def fail(source, target):
            if Path(target).name == "second.txt":
                raise OSError("disk full")
            return original(source, target)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory).resolve()
            with patch.object(service.os, "link", side_effect=fail), self.assertRaises(OSError):
                generate(data, str(target), target / "unrelated-lab")
            self.assertEqual(list(target.iterdir()), [])

    def test_generation_traversal_never_writes_outside_destination(self):
        data = request()
        data["yaml"] = '- file: "../outside.txt"\n  content: no\n'
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory).resolve() / "out"
            target.mkdir()
            generate(data, str(target), target.parent / "lab")
            self.assertFalse((target.parent / "outside.txt").exists())
            self.assertEqual([path.name for path in target.iterdir()], [".._outside.txt"])

    def test_generation_timeout_does_not_touch_output_or_block_next_render(self):
        data = request()
        data["files"]["nested/source.txt"] = "{mp.py: __import__('time').sleep(10)}"
        with patch.object(service, "GENERATION_TIMEOUT_SECONDS", 0.1):
            with self.assertRaises(ServiceError) as caught:
                render_generation(data)
        self.assertEqual(caught.exception.code, "TIMEOUT")
        self.assertEqual(render_generation(request())[0]["content"], "Hello Sample: 5")

    def test_included_project_error_retains_its_kind(self):
        data = request()
        data["yaml"] = "- project_template: nested/Broken"
        data["projects"]["nested/Broken.yaml"] = "- file-template: wrong"
        result = preview(data)
        self.assertEqual(result["error"]["template_kind"], "project_template")
        with self.assertRaises(ServiceError) as caught:
            render_generation(data)
        self.assertEqual(caught.exception.template_kind, "project_template")

    def test_pipe_service_roundtrip_and_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = dict(os.environ, MAKEPROJECT_LAB_DATA_DIR=directory)
            commands = [{"version": 1, "action": "load", "seed": workspace()},
                        {"version": 1, "action": "session", "state": {"title": "Recovered"}}]
            result = subprocess.run([sys.executable, str(Path(__file__).with_name("worker.py")), "--service"],
                                    input="".join(json.dumps(command) + "\n" for command in commands),
                                    capture_output=True, text=True, env=environment, check=True)
            responses = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(len(responses), 2)
            self.assertTrue(all(item["ok"] for item in responses))
            reopened = LibraryService(directory).handle({"version": 1, "action": "load"})
            self.assertEqual(reopened["session"], {"title": "Recovered"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
