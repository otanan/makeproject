"""Reorganization transactions always use disposable libraries and imports."""

import base64
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import management
import service
from management import ManagementError
from service import LibraryService, ServiceError


def sample():
    return {
        "projects": {
            "Demo.yaml": '# Preserve this comment\n- file: output.txt\n  template: \'nested/source.txt\' # keep quote\n',
            "Other.yaml": '- folder: resources\n  template: nested\n',
            "group/Included.yaml": '- file_template: nested/source.txt\n',
            "Caller.yaml": '- project_template: group/Included\n',
        },
        "files": {"nested/source.txt": "Saved source", "unrelated.txt": "Saved elsewhere", ".gitignore": "*.tmp"},
        "binaryFiles": {"nested/logo.png": base64.b64encode(b"\x89PNG\x00\xff").decode()},
        "folders": ["nested/empty", "destination"],
        "projectFolders": ["group/empty"],
    }


class ManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="makeproject-management-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "lab"
        self.service = LibraryService(self.root, self.base / "production")
        self.snapshot = self.call("load", seed=sample())
        self.session = {"version": 1, "baseRevision": self.snapshot["revision"], "dirty": False, "state": {
            "workspace": deepcopy(self.snapshot["workspace"]), "settings": deepcopy(self.snapshot["settings"]),
            "project": "group/Included.yaml", "file": "nested/source.txt", "title": "My title", "tokens": {"name": "A"},
            "projectDetails": {"group/Included.yaml": {"title": "My title", "tokens": {"name": "A"}}},
            "layout": {"left": 240}, "unknown_future_state": {"preserve": True},
        }}

    def call(self, action, **fields):
        return self.service.handle({"version": 1, "action": action, **fields})

    def manage(self, kind, collection="files", **fields):
        result = self.call("manage", expectedRevision=self.snapshot["revision"], session=self.session,
                           operation={"kind": kind, "collection": collection, **fields})
        self.snapshot, self.session = result["snapshot"], result["session"]
        return result

    def assert_untouched(self):
        loaded = self.call("load")
        self.assertEqual(loaded["workspace"], self.snapshot["workspace"])
        self.assertEqual(loaded["revision"], self.snapshot["revision"])

    def test_rename_refactors_saved_and_dirty_drafts_separately(self):
        draft = self.session["state"]
        draft["workspace"]["projects"]["Demo.yaml"] += "# Unsaved project change\n"
        draft["workspace"]["files"]["nested/source.txt"] = "Unsaved selected text"
        draft["workspace"]["files"]["unrelated.txt"] = "Unsaved other text"
        draft["settings"]["python_preamble"] = "unsaved = True"
        result = self.manage("rename", path="nested/source.txt", destination="nested/renamed.txt")
        saved, current = result["snapshot"], result["session"]["state"]
        self.assertEqual(saved["workspace"]["files"]["nested/renamed.txt"], "Saved source")
        self.assertEqual(saved["workspace"]["files"]["unrelated.txt"], "Saved elsewhere")
        self.assertEqual(saved["settings"]["python_preamble"], "")
        self.assertNotIn("Unsaved project change", saved["workspace"]["projects"]["Demo.yaml"])
        self.assertEqual(current["workspace"]["files"]["nested/renamed.txt"], "Unsaved selected text")
        self.assertEqual(current["workspace"]["files"]["unrelated.txt"], "Unsaved other text")
        self.assertEqual(current["settings"]["python_preamble"], "unsaved = True")
        self.assertTrue(current["workspace"]["projects"]["Demo.yaml"].endswith("# Unsaved project change\n"))
        self.assertIn("template: 'nested/renamed.txt' # keep quote", saved["workspace"]["projects"]["Demo.yaml"])
        self.assertEqual(current["file"], "nested/renamed.txt")
        self.assertEqual(current["unknown_future_state"], {"preserve": True})
        self.assertTrue(result["session"]["dirty"])
        self.assertEqual(result["session"]["baseRevision"], result["snapshot"]["revision"])
        self.assertEqual(self.call("load")["session"], result["session"])
        self.assertEqual(result["pathMoves"], [{"collection": "files", "from": "nested/source.txt", "to": "nested/renamed.txt"}])

    def test_folder_move_updates_folder_and_descendant_references(self):
        result = self.manage("move", path="nested", destination="destination/resources")
        data = result["snapshot"]["workspace"]
        self.assertIn("destination/resources/source.txt", data["files"])
        self.assertIn("destination/resources/logo.png", data["binaryFiles"])
        self.assertIn("destination/resources/empty", data["folders"])
        self.assertNotIn("nested", data["folders"])
        self.assertIn("template: destination/resources", data["projects"]["Other.yaml"])
        self.assertIn("destination/resources/source.txt", data["projects"]["group/Included.yaml"])
        self.assertFalse(result["session"]["dirty"])

    def test_moving_last_file_preserves_original_empty_parent(self):
        self.manage("move", path="unrelated.txt", destination="new/sub/file.txt")
        result = self.manage("move", path="new/sub/file.txt", destination="back.txt")
        self.assertIn("new/sub", result["snapshot"]["workspace"]["folders"])
        self.assertTrue((self.root / "library/files/new/sub").is_dir())

    def test_project_rename_updates_include_and_details(self):
        result = self.manage("rename", "projects", path="group/Included.yaml", destination="group/Renamed.yaml")
        self.assertEqual(result["snapshot"]["workspace"]["projects"]["Caller.yaml"], "- project_template: group/Renamed\n")
        self.assertEqual(result["session"]["state"]["project"], "group/Renamed.yaml")
        self.assertEqual(result["session"]["state"]["projectDetails"]["group/Renamed.yaml"]["title"], "My title")
        self.assertEqual(result["session"]["state"]["title"], "My title")

    def test_project_creation_preserves_active_unsaved_details(self):
        self.session["state"]["title"] = "Fresh unsaved title"
        self.session["state"]["tokens"] = {"author": "Latest author"}
        self.session["state"]["projectDetails"] = {}
        result = self.manage("create_file", "projects", destination="New.yaml", content="- file: new")
        stored = result["session"]["state"]["projectDetails"]["group/Included.yaml"]
        self.assertEqual(stored, {"title": "Fresh unsaved title", "tokens": {"author": "Latest author"}})
        self.assertEqual(result["session"]["state"]["project"], "New.yaml")
        self.assertEqual(result["session"]["state"]["title"], "")

    def test_duplicate_active_project_copies_current_details(self):
        self.session["state"]["title"] = "Edited title"
        self.session["state"]["tokens"] = {"new": "Edited field"}
        self.session["state"]["projectDetails"] = {}
        result = self.manage("duplicate", "projects", path="group/Included.yaml", destination="New.yaml")
        state = result["session"]["state"]
        self.assertEqual(state["title"], "Edited title")
        self.assertEqual(state["tokens"], {"new": "Edited field"})
        self.assertEqual(state["projectDetails"]["New.yaml"], state["projectDetails"]["group/Included.yaml"])

    def test_project_extension_rename_preserves_explicit_and_extensionless_references(self):
        self.session["state"]["workspace"]["projects"]["Caller.yaml"] = (
            '# Keep\n- project_template: group/Included\n'
            "- project_template: 'group/Included.yaml' # explicit\n"
            '- project_template: "./group/Included.yml" # alternate\n'
            "- file: literal\n  content: 'project_template: group/Included'\n")
        result = self.manage("rename", "projects", path="group/Included.yaml", destination="group/Renamed.yml")
        text = result["session"]["state"]["workspace"]["projects"]["Caller.yaml"]
        self.assertIn("- project_template: group/Renamed\n", text)
        self.assertIn("- project_template: 'group/Renamed.yml' # explicit", text)
        self.assertIn('- project_template: "./group/Renamed.yml" # alternate', text)
        self.assertIn("content: 'project_template: group/Included'", text)
        result = self.manage("rename", "projects", path="group/Renamed.yml", destination="group/Final.yaml")
        text = result["session"]["state"]["workspace"]["projects"]["Caller.yaml"]
        self.assertIn("'group/Final.yaml' # explicit", text)
        self.assertIn('"./group/Final.yaml" # alternate', text)

    def test_explicit_yml_include_previews_before_and_after_refactor(self):
        from engine_adapter import preview
        self.manage("create_file", "projects", destination="Extra.yml", content="- file: extra.txt\n  content: Extra")
        self.session["state"]["workspace"]["projects"]["Caller.yaml"] = "- project_template: Extra.yml"
        before = self.session["state"]["workspace"]
        result = preview({"revision": 1, "yaml": before["projects"]["Caller.yaml"], "projects": before["projects"], "files": before["files"]})
        self.assertNotIn("error", result)
        self.assertEqual(result["tree"][0]["content"], "Extra")
        self.assertNotIn("warning", result)
        renamed = self.manage("rename", "projects", path="Extra.yml", destination="Extra renamed.yaml")["session"]["state"]["workspace"]
        result = preview({"revision": 2, "yaml": renamed["projects"]["Caller.yaml"], "projects": renamed["projects"], "files": renamed["files"]})
        self.assertNotIn("error", result)
        self.assertEqual(result["tree"][0]["content"], "Extra")
        self.assertNotIn("warning", result)

    def test_project_folder_move_updates_includes_and_details(self):
        result = self.manage("move", "projects", path="group", destination="nested/group")
        self.assertIn("nested/group/Included", result["snapshot"]["workspace"]["projects"]["Caller.yaml"])
        self.assertIn("nested/group/Included.yaml", result["session"]["state"]["projectDetails"])
        self.assertIn("nested/group/empty", result["snapshot"]["workspace"]["projectFolders"])

    def assert_tree_state_persisted(self, expected):
        self.assertEqual(self.session["state"]["treeState"], expected)
        self.assertEqual(self.call("load")["session"]["state"]["treeState"], expected)
        self.assertFalse(self.session["dirty"], "Folder display state must not dirty saved template contents")

    def test_file_folder_closed_state_follows_rename_move_copy_and_delete_without_changing_preview(self):
        expected = {
            "files": ["nested", "nested/empty", "destination"], "projects": ["group"],
            "preview": {"group/Included.yaml": ["nested", "nested/empty"], "Demo.yaml": ["Output"]},
        }
        self.session["state"]["treeState"] = deepcopy(expected)
        self.manage("rename", path="nested", destination="renamed")
        expected["files"] = ["renamed", "renamed/empty", "destination"]
        self.assert_tree_state_persisted(expected)

        self.manage("move", path="renamed", destination="destination/resources")
        expected["files"] = ["destination/resources", "destination/resources/empty", "destination"]
        self.assert_tree_state_persisted(expected)

        self.manage("duplicate", path="destination/resources", destination="copy")
        expected["files"] += ["copy", "copy/empty"]
        self.assert_tree_state_persisted(expected)

        self.manage("delete", path="destination/resources")
        expected["files"] = ["destination", "copy", "copy/empty"]
        self.assert_tree_state_persisted(expected)

    def test_project_folder_closed_state_and_preview_keys_follow_rename_move_copy_delete(self):
        expected = {
            "projects": ["group", "group/empty"], "files": ["nested"],
            "preview": {"group/Included.yaml": ["Output", "Output/preamble"], "Demo.yaml": ["Demo output"]},
        }
        self.session["state"]["treeState"] = deepcopy(expected)
        self.manage("rename", "projects", path="group", destination="renamed")
        expected["projects"] = ["renamed", "renamed/empty"]
        expected["preview"]["renamed/Included.yaml"] = expected["preview"].pop("group/Included.yaml")
        self.assert_tree_state_persisted(expected)

        self.manage("move", "projects", path="renamed", destination="destination/group")
        expected["projects"] = ["destination/group", "destination/group/empty"]
        expected["preview"]["destination/group/Included.yaml"] = expected["preview"].pop("renamed/Included.yaml")
        self.assert_tree_state_persisted(expected)

        self.manage("duplicate", "projects", path="destination/group", destination="copy")
        expected["projects"] += ["copy", "copy/empty"]
        expected["preview"]["copy/Included.yaml"] = ["Output", "Output/preamble"]
        self.assert_tree_state_persisted(expected)
        self.assertIsNot(self.session["state"]["treeState"]["preview"]["copy/Included.yaml"],
                         self.session["state"]["treeState"]["preview"]["destination/group/Included.yaml"])

        self.manage("delete", "projects", path="destination/group")
        expected["projects"] = ["copy", "copy/empty"]
        expected["preview"].pop("destination/group/Included.yaml")
        self.assert_tree_state_persisted(expected)

    def test_single_project_preview_state_follows_name_and_parent_changes(self):
        expected = {"projects": ["group/empty"], "files": ["nested"],
                    "preview": {"group/Included.yaml": ["Output/preamble"], "Demo.yaml": []}}
        self.session["state"]["treeState"] = deepcopy(expected)
        self.manage("rename", "projects", path="group/Included.yaml", destination="group/Renamed.yml")
        expected["preview"]["group/Renamed.yml"] = expected["preview"].pop("group/Included.yaml")
        self.assert_tree_state_persisted(expected)
        self.manage("move", "projects", path="group/Renamed.yml", destination="Moved.yaml")
        expected["preview"]["Moved.yaml"] = expected["preview"].pop("group/Renamed.yml")
        self.assert_tree_state_persisted(expected)
        self.manage("duplicate", "projects", path="Moved.yaml", destination="Copy.yaml")
        expected["preview"]["Copy.yaml"] = ["Output/preamble"]
        self.assert_tree_state_persisted(expected)
        self.manage("delete", "projects", path="Moved.yaml")
        expected["preview"].pop("Moved.yaml")
        self.assert_tree_state_persisted(expected)

    def test_file_template_changes_leave_folder_and_project_preview_preferences_unchanged(self):
        expected = {"projects": ["group"], "files": ["nested", "destination"],
                    "preview": {"Demo.yaml": ["Output"], "group/Included.yaml": []}}
        self.session["state"]["treeState"] = deepcopy(expected)
        for kind, path, destination in (
            ("rename", "nested/source.txt", "nested/renamed.txt"),
            ("move", "nested/renamed.txt", "destination/moved.txt"),
            ("duplicate", "destination/moved.txt", "copy.txt"),
            ("delete", "destination/moved.txt", None),
        ):
            with self.subTest(kind=kind):
                self.manage(kind, path=path, **({"destination": destination} if destination else {}))
                self.assert_tree_state_persisted(expected)

    def test_duplicate_uses_current_draft_without_saving_original(self):
        self.session["state"]["workspace"]["files"]["nested/source.txt"] = "Draft to duplicate"
        result = self.manage("duplicate", path="nested/source.txt", destination="copied.txt")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["copied.txt"], "Draft to duplicate")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["nested/source.txt"], "Saved source")
        self.assertEqual(result["session"]["state"]["file"], "copied.txt")
        self.assertTrue(result["session"]["dirty"])
        self.assertIn("nested/source.txt", result["snapshot"]["workspace"]["projects"]["Demo.yaml"])

    def test_duplicate_folder_copies_binary_and_empty_descendants(self):
        result = self.manage("duplicate", path="nested", destination="copy")
        self.assertEqual(self.service.assets.resolve(result["snapshot"]["workspace"]["binaryFiles"]["copy/logo.png"]).read_bytes(), base64.b64decode(sample()["binaryFiles"]["nested/logo.png"]))
        self.assertIn("copy/empty", result["snapshot"]["workspace"]["folders"])
        self.assertIn("nested/source.txt", result["snapshot"]["workspace"]["files"])

    def test_duplicate_and_native_import_preserve_executable_permissions(self):
        source = self.root / "library/files/nested/source.txt"
        source.chmod(0o750)
        self.manage("duplicate", path="nested", destination="copy")
        self.assertEqual((self.root / "library/files/copy/source.txt").stat().st_mode & 0o777, 0o750)
        imported = self.base / "executable.sh"
        imported.write_text("#!/bin/sh\necho Hello\n")
        imported.chmod(0o755)
        self.manage("import_paths", targetFolder="", paths=[str(imported)])
        self.assertEqual((self.root / "library/files/executable.sh").stat().st_mode & 0o777, 0o755)
        self.assertEqual(imported.stat().st_mode & 0o777, 0o755)

    def test_create_nested_entries_in_both_libraries(self):
        self.session["state"]["workspace"]["files"]["unrelated.txt"] = "Keep dirty"
        self.manage("create_folder", destination="new/folder/empty")
        self.manage("create_folder", "projects", destination="new/projects")
        self.manage("create_file", "projects", destination="new/projects/New.yaml", content="- file: hello.txt\n")
        result = self.manage("create_file", destination="new/folder/hello.txt", content="hello")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["new/folder/hello.txt"], "hello")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["unrelated.txt"], "Saved elsewhere")
        self.assertEqual(result["session"]["state"]["workspace"]["files"]["unrelated.txt"], "Keep dirty")
        self.assertEqual(result["session"]["state"]["project"], "new/projects/New.yaml")

    def test_delete_retains_saved_library_and_latest_unsaved_draft_in_backup(self):
        self.session["state"]["workspace"]["files"]["nested/source.txt"] = "Latest not yet autosaved"
        original_session = deepcopy(self.session)
        result = self.manage("delete", path="nested")
        self.assertNotIn("nested/source.txt", result["snapshot"]["workspace"]["files"])
        self.assertNotIn("nested/logo.png", result["snapshot"]["workspace"]["binaryFiles"])
        backup = next((self.root / "backups").iterdir())
        self.assertEqual((backup / "files/nested/source.txt").read_text(), "Saved source")
        self.assertEqual(json.loads((backup / "recovered-session.json").read_text()), original_session)
        self.assertEqual(result["deletedPaths"], [{"collection": "files", "path": "nested"}])
        self.assertIn("nested/source.txt", result["snapshot"]["workspace"]["projects"]["Demo.yaml"])
        self.assertFalse(result["session"]["dirty"])

    def test_delete_project_folder_removes_only_its_details(self):
        self.session["state"]["projectDetails"]["Caller.yaml"] = {"title": "Caller", "tokens": {}}
        result = self.manage("delete", "projects", path="group")
        self.assertNotIn("group/Included.yaml", result["session"]["state"]["projectDetails"])
        self.assertEqual(result["session"]["state"]["title"], "Caller")
        self.assertEqual(result["session"]["state"]["projectDetails"]["Caller.yaml"]["title"], "Caller")

    def test_stale_saved_revision_or_session_aborts_before_change(self):
        old = self.snapshot["revision"]
        self.snapshot["revision"] = "stale"
        with self.assertRaises(ServiceError) as caught:
            self.manage("delete", path="nested")
        self.assertEqual(caught.exception.code, "CONFLICT")
        self.snapshot["revision"] = old
        self.session["baseRevision"] = "stale"
        with self.assertRaises(ManagementError) as caught:
            self.manage("delete", path="nested")
        self.assertEqual(caught.exception.code, "CONFLICT")
        self.assert_untouched()

    def test_invalid_yaml_aborts_before_renaming_anything(self):
        self.session["state"]["workspace"]["projects"]["Demo.yaml"] = "- file_template: [nested/source.txt"
        with self.assertRaises(ManagementError) as caught:
            self.manage("rename", path="nested/source.txt", destination="renamed.txt")
        self.assertEqual(caught.exception.code, "REFACTOR_CONFLICT")
        self.assertEqual(caught.exception.template_name, "Demo.yaml")
        self.assert_untouched()
        self.assertFalse((self.root / "backups").exists())

    def test_shared_yaml_anchor_aborts_without_corrupting_other_values(self):
        self.session["state"]["workspace"]["projects"]["Demo.yaml"] = "- file_template: &value nested/source.txt\n- file: *value\n"
        with self.assertRaises(ManagementError):
            self.manage("rename", path="nested/source.txt", destination="renamed.txt")
        self.assert_untouched()

    def test_shorthand_folders_named_like_hyphenated_keywords_keep_child_references(self):
        source = "".join(f"- {name}:\n    - file_template: nested/source.txt\n" for name in ("file-template", "folder-template", "project-template"))
        self.session["state"]["workspace"]["projects"]["Shorthand.yaml"] = source
        result = self.manage("rename", path="nested", destination="renamed")
        text = result["session"]["state"]["workspace"]["projects"]["Shorthand.yaml"]
        self.assertEqual(text.count("file_template: renamed/source.txt"), 3)
        self.assertIn("- file-template:\n", text)
        self.assertIn("- folder-template:\n", text)
        self.assertIn("- project-template:\n", text)

    def test_dynamic_and_inline_content_references_remain_opaque(self):
        project = "- file_template: '{mp:folder}/source.txt'\n- file: x\n  content: 'template: nested/source.txt'\n"
        self.session["state"]["workspace"]["projects"]["Dynamic.yaml"] = project
        result = self.manage("rename", path="nested", destination="other")
        self.assertEqual(result["session"]["state"]["workspace"]["projects"]["Dynamic.yaml"], project)
        self.assertNotIn("Dynamic.yaml", result["snapshot"]["workspace"]["projects"])

    def test_collisions_unsafe_names_and_descendant_moves_are_rejected(self):
        cases = [
            {"path": "nested", "destination": "nested/sub/child"},
            {"path": "nested", "destination": "destination"},
            {"path": "nested/source.txt", "destination": "UNRELATED.txt"},
            {"path": "nested/source.txt", "destination": "unrelated.txt/child"},
            {"path": "nested/source.txt", "destination": "../escape"},
            {"path": "nested/source.txt", "destination": "bad:name"},
            {"path": "nested/source.txt", "destination": " /name"},
            {"path": "nested/source.txt", "destination": "bad\tname"},
        ]
        for fields in cases:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.manage("move", **fields)
        self.assert_untouched()

    def test_case_only_rename_succeeds_and_updates_references(self):
        result = self.manage("rename", path="nested/source.txt", destination="nested/Source.txt")
        self.assertNotIn("nested/source.txt", result["snapshot"]["workspace"]["files"])
        self.assertIn("nested/Source.txt", result["snapshot"]["workspace"]["projects"]["Demo.yaml"])

    def test_binary_move_preserves_bytes_and_permissions(self):
        (self.root / "library/files/nested/logo.png").chmod(0o640)
        result = self.manage("move", path="nested/logo.png", destination="logo.png")
        self.assertEqual((self.root / "library/files/logo.png").read_bytes(), b"\x89PNG\x00\xff")
        self.assertEqual((self.root / "library/files/logo.png").stat().st_mode & 0o777, 0o640)
        self.assertFalse(result["session"]["dirty"])

    def test_browser_import_keeps_both_names_and_preserves_bytes(self):
        entries = [
            {"path": "nested", "kind": "folder"},
            {"path": "nested/empty/deeper", "kind": "folder"},
            {"path": "nested/.gitignore", "kind": "file", "data": base64.b64encode(b"*.cache\n").decode()},
            {"path": "nested/view.svg", "kind": "file", "data": base64.b64encode(b"<svg/>").decode()},
            {"path": "nested/view.pdf", "kind": "file", "data": base64.b64encode(b"%PDF-ASCII-BUT-BINARY").decode()},
        ]
        result = self.manage("import_entries", targetFolder="", entries=entries, choices={"nested": "keep-both"})
        workspace = result["snapshot"]["workspace"]
        self.assertEqual(result["importedPaths"], ["nested (2)"])
        self.assertIn("nested (2)/empty/deeper", workspace["folders"])
        self.assertEqual(workspace["files"]["nested (2)/.gitignore"], "*.cache\n")
        self.assertEqual(workspace["files"]["nested (2)/view.svg"], "<svg/>")
        self.assertIn("nested (2)/view.pdf", workspace["binaryFiles"])
        self.assertEqual(workspace["files"]["nested/source.txt"], "Saved source")
        self.assertFalse(result["session"]["dirty"])

    def test_native_folder_import_preserves_sources_and_nested_empty_folders(self):
        source = self.base / "Finder folder"
        (source / "nested/empty").mkdir(parents=True)
        (source / ".gitignore").write_text(".*\n")
        (source / "nested/icon.bin").write_bytes(b"\x00\xff")
        result = self.manage("import_paths", targetFolder="destination", paths=[str(source)])
        target = self.root / "library/files/destination/Finder folder"
        self.assertTrue((target / "nested/empty").is_dir())
        self.assertEqual((target / "nested/icon.bin").read_bytes(), b"\x00\xff")
        self.assertEqual((source / ".gitignore").read_text(), ".*\n")
        self.assertEqual(result["importedPaths"], ["destination/Finder folder"])
        result = self.manage("import_paths", targetFolder="destination", paths=[str(source)], choices={"destination/Finder folder": "keep-both"})
        self.assertEqual(result["importedPaths"], ["destination/Finder folder (2)"])

    def test_duplicate_finder_basenames_get_independent_names(self):
        paths = []
        for name in ("a", "b"):
            parent = self.base / name
            parent.mkdir()
            path = parent / "same.txt"
            path.write_text(name)
            paths.append(str(path))
        result = self.manage("import_paths", targetFolder="", paths=paths, choices={"same.txt": "keep-both"})
        self.assertEqual(result["snapshot"]["workspace"]["files"]["same.txt"], "a")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["same (2).txt"], "b")

    def test_case_colliding_import_roots_get_distinct_keep_both_names(self):
        values = [{"path": "x", "kind": "folder"}, {"path": "X/y", "kind": "file", "data": ""}]
        result = self.manage("import_entries", targetFolder="", entries=values, choices={"x": "keep-both", "X": "keep-both"})
        self.assertEqual(result["importedPaths"], ["x", "X (2)"])
        self.assertIn("X (2)/y", result["snapshot"]["workspace"]["files"])
        self.assertTrue((self.root / "library/files/x").is_dir())
        self.assertTrue((self.root / "library/files/X (2)/y").is_file())

    def review_import(self, kind="import_entries", collection="files", **fields):
        return self.call("review_import", expectedRevision=self.snapshot["revision"], session=self.session,
                         operation={"kind": kind, "collection": collection, **fields})

    def test_import_review_and_cancel_leave_saved_bytes_drafts_and_assets_untouched(self):
        source = self.base / "logo.png"
        source.write_bytes(b"new-image-not-yet-ingested")
        self.session["state"]["settings"]["python_preamble"] = "unsaved = 1"
        self.call("session", state=self.session)
        before = {str(path.relative_to(self.root)): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        result = self.review_import("import_paths", targetFolder="nested", paths=[str(source)])
        self.assertEqual(result["revision"], self.snapshot["revision"])
        self.assertEqual(result["conflicts"], [{"path": "nested/logo.png", "existingPath": "nested/logo.png",
                          "existingKind": "file", "incomingKind": "file", "canOverwrite": True}])
        after = {str(path.relative_to(self.root)): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(after, before)
        self.assertEqual(source.read_bytes(), b"new-image-not-yet-ingested")

    def test_import_conflicts_require_explicit_choices_and_do_not_partially_import(self):
        values = [{"path": "fresh.txt", "kind": "file", "data": ""},
                  {"path": "source.txt", "kind": "file", "data": base64.b64encode(b"replacement").decode()}]
        review = self.review_import(targetFolder="nested", entries=values)
        self.assertEqual([item["path"] for item in review["conflicts"]], ["nested/source.txt"])
        for choices in (None, {}, {"nested/source.txt": "skip"}, {"wrong.txt": "overwrite"}):
            with self.subTest(choices=choices), self.assertRaises(ManagementError):
                self.manage("import_entries", targetFolder="nested", entries=values, choices=choices)
            self.assert_untouched()
            self.assertFalse((self.root / "library/files/nested/fresh.txt").exists())

    def test_overwrite_replaces_saved_and_selected_draft_but_archives_both_and_keeps_other_edits(self):
        self.session["state"]["workspace"]["files"]["nested/source.txt"] = "Unsaved old source"
        self.session["state"]["workspace"]["files"]["unrelated.txt"] = "Unsaved unrelated"
        self.session["state"]["settings"]["python_preamble"] = "unsaved = True"
        submitted = deepcopy(self.session)
        saved_projects = deepcopy(self.snapshot["workspace"]["projects"])
        result = self.manage("import_entries", targetFolder="nested", choices={"nested/source.txt": "overwrite"},
                             entries=[{"path": "source.txt", "kind": "file", "data": base64.b64encode(b"Incoming replacement").decode()}])
        saved, draft = result["snapshot"]["workspace"], result["session"]["state"]
        self.assertEqual(saved["files"]["nested/source.txt"], "Incoming replacement")
        self.assertEqual(draft["workspace"]["files"]["nested/source.txt"], "Incoming replacement")
        self.assertEqual(draft["file"], "nested/source.txt")
        self.assertEqual(saved["files"]["unrelated.txt"], "Saved elsewhere")
        self.assertEqual(draft["workspace"]["files"]["unrelated.txt"], "Unsaved unrelated")
        self.assertEqual(draft["settings"]["python_preamble"], "unsaved = True")
        self.assertEqual(result["snapshot"]["settings"]["python_preamble"], "")
        self.assertEqual(result["overwrittenPaths"], ["nested/source.txt"])
        self.assertEqual(result["pathMoves"], [])
        self.assertEqual(saved["projects"], saved_projects)
        backup = next((self.root / "backups").iterdir())
        self.assertEqual((backup / "files/nested/source.txt").read_text(), "Saved source")
        self.assertEqual(json.loads((backup / "recovered-session.json").read_text()), submitted)

    def test_overwrite_binary_and_text_classification_removes_old_kind(self):
        values = [{"path": "source.txt", "kind": "file", "data": base64.b64encode(b"\x00\xffbinary").decode()}]
        result = self.manage("import_entries", targetFolder="nested", entries=values, choices={"nested/source.txt": "overwrite"})
        self.assertNotIn("nested/source.txt", result["snapshot"]["workspace"]["files"])
        self.assertIn("nested/source.txt", result["snapshot"]["workspace"]["binaryFiles"])
        self.assertEqual((self.root / "library/files/nested/source.txt").read_bytes(), b"\x00\xffbinary")
        values[0]["data"] = base64.b64encode(b"back to text").decode()
        result = self.manage("import_entries", targetFolder="nested", entries=values, choices={"nested/source.txt": "overwrite"})
        self.assertNotIn("nested/source.txt", result["snapshot"]["workspace"]["binaryFiles"])
        self.assertEqual(result["snapshot"]["workspace"]["files"]["nested/source.txt"], "back to text")

    def test_import_overwrite_preserves_canonical_case_and_yaml_extension_references(self):
        values = [{"path": "SOURCE.TXT", "kind": "file", "data": base64.b64encode(b"case replacement").decode()}]
        review = self.review_import(targetFolder="nested", entries=values)
        self.assertEqual(review["conflicts"][0]["existingPath"], "nested/source.txt")
        result = self.manage("import_entries", targetFolder="nested", entries=values, choices={"nested/SOURCE.TXT": "overwrite"})
        self.assertEqual(result["importedPaths"], ["nested/source.txt"])
        self.assertNotIn("nested/SOURCE.TXT", result["snapshot"]["workspace"]["files"])
        self.assertIn("nested/source.txt", result["snapshot"]["workspace"]["projects"]["Demo.yaml"])
        values = [{"path": "Demo.yml", "kind": "file", "data": base64.b64encode(b"- file: replacement").decode()}]
        review = self.review_import(collection="projects", targetFolder="", entries=values)
        self.assertEqual(review["conflicts"][0]["existingPath"], "Demo.yaml")
        result = self.manage("import_entries", "projects", targetFolder="", entries=values, choices={"Demo.yml": "overwrite"})
        self.assertEqual(result["snapshot"]["workspace"]["projects"]["Demo.yaml"], "- file: replacement")
        self.assertNotIn("Demo.yml", result["snapshot"]["workspace"]["projects"])

    def test_unicode_alias_overwrite_keeps_the_existing_template_spelling(self):
        self.manage("create_file", destination="café.txt", content="old")
        existing = next(path for path in self.snapshot["workspace"]["files"] if management.folded(path) == "café.txt")
        proposed = "cafe\u0301.txt"
        values = [{"path": proposed, "kind": "file", "data": base64.b64encode(b"new").decode()}]
        review = self.review_import(targetFolder="", entries=values)
        self.assertEqual(review["conflicts"][0]["existingPath"], existing)
        result = self.manage("import_entries", targetFolder="", entries=values, choices={proposed: "overwrite"})
        self.assertEqual(result["importedPaths"], [existing])
        self.assertEqual(result["snapshot"]["workspace"]["files"][existing], "new")
        self.assertEqual(sum(management.folded(path) == "café.txt" for path in result["snapshot"]["workspace"]["files"]), 1)

    def test_native_binary_overwrite_keeps_source_and_archives_previous_bytes(self):
        source = self.base / "logo.png"
        source.write_bytes(b"\x89PNG\x00new-binary-content")
        result = self.manage("import_paths", targetFolder="nested", paths=[str(source)], choices={"nested/logo.png": "overwrite"})
        self.assertEqual((self.root / "library/files/nested/logo.png").read_bytes(), source.read_bytes())
        self.assertIn("nested/logo.png", result["snapshot"]["workspace"]["binaryFiles"])
        self.assertNotIn("nested/logo (2).png", result["snapshot"]["workspace"]["binaryFiles"])
        backup = next((self.root / "backups").iterdir())
        self.assertEqual((backup / "files/nested/logo.png").read_bytes(), b"\x89PNG\x00\xff")
        self.assertEqual(source.read_bytes(), b"\x89PNG\x00new-binary-content")

    def test_folder_type_conflicts_cannot_overwrite_and_keep_both_preserves_subtrees(self):
        for values in ([{"path": "nested", "kind": "file", "data": ""}],
                       [{"path": "nested", "kind": "folder"}, {"path": "nested/new.txt", "kind": "file", "data": ""}]):
            review = self.review_import(targetFolder="", entries=values)
            self.assertFalse(review["conflicts"][0]["canOverwrite"])
            with self.assertRaises(ManagementError):
                self.manage("import_entries", targetFolder="", entries=values, choices={"nested": "overwrite"})
            self.assert_untouched()
        result = self.manage("import_entries", targetFolder="", entries=values, choices={"nested": "keep-both"})
        self.assertIn("nested (2)/new.txt", result["snapshot"]["workspace"]["files"])
        self.assertEqual(result["snapshot"]["workspace"]["files"]["nested/source.txt"], "Saved source")

    def test_duplicate_incoming_names_offer_keep_both_without_silent_overwrite(self):
        paths = []
        for parent_name in ("first", "second"):
            directory = self.base / parent_name
            directory.mkdir()
            path = directory / "same.txt"
            path.write_text(parent_name)
            paths.append(str(path))
        review = self.review_import("import_paths", targetFolder="", paths=paths)
        self.assertEqual(len(review["conflicts"]), 1)
        self.assertTrue(review["conflicts"][0]["incomingDuplicate"])
        self.assertFalse(review["conflicts"][0]["canOverwrite"])
        for choices in ({}, {"same.txt": "overwrite"}):
            with self.assertRaises(ManagementError):
                self.manage("import_paths", targetFolder="", paths=paths, choices=choices)
        self.assert_untouched()
        result = self.manage("import_paths", targetFolder="", paths=paths, choices={"same.txt": "keep-both"})
        self.assertEqual(result["snapshot"]["workspace"]["files"]["same.txt"], "first")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["same (2).txt"], "second")

    def test_keep_both_reserves_incoming_names_and_does_not_create_phantom_conflicts(self):
        self.manage("create_file", destination="a.txt", content="existing")
        values = [{"path": "a.txt", "kind": "file", "data": base64.b64encode(b"first incoming").decode()},
                  {"path": "a (2).txt", "kind": "file", "data": base64.b64encode(b"second incoming").decode()}]
        review = self.review_import(targetFolder="", entries=values)
        self.assertEqual([item["path"] for item in review["conflicts"]], ["a.txt"])
        result = self.manage("import_entries", targetFolder="", entries=values, choices={"a.txt": "keep-both"})
        self.assertEqual(result["snapshot"]["workspace"]["files"]["a.txt"], "existing")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["a (2).txt"], "second incoming")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["a (3).txt"], "first incoming")

    def test_mixed_batch_overwrite_does_not_need_keep_both_for_free_incoming_suffix(self):
        self.manage("create_file", destination="a.txt", content="existing")
        values = [{"path": "a.txt", "kind": "file", "data": base64.b64encode(b"first incoming").decode()},
                  {"path": "a (2).txt", "kind": "file", "data": base64.b64encode(b"second incoming").decode()}]
        review = self.review_import(targetFolder="", entries=values)
        self.assertEqual([item["path"] for item in review["conflicts"]], ["a.txt"])
        result = self.manage("import_entries", targetFolder="", entries=values, choices={"a.txt": "overwrite"})
        self.assertEqual(result["snapshot"]["workspace"]["files"]["a.txt"], "first incoming")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["a (2).txt"], "second incoming")
        self.assertNotIn("a (3).txt", result["snapshot"]["workspace"]["files"])

    def test_import_commit_rechecks_disk_revision_after_review(self):
        values = [{"path": "source.txt", "kind": "file", "data": ""}]
        self.review_import(targetFolder="nested", entries=values)
        path = self.root / "library/files/nested/source.txt"
        path.write_text("External update after review")
        with self.assertRaises(ServiceError) as caught:
            self.manage("import_entries", targetFolder="nested", entries=values, choices={"nested/source.txt": "overwrite"})
        self.assertEqual(caught.exception.code, "CONFLICT")
        self.assertEqual(path.read_text(), "External update after review")

    def test_overwrite_publication_failure_restores_original_file(self):
        original_replace = service.os.replace
        def fail_publication(source, destination):
            if Path(source).name.startswith(".stage-") and Path(destination) == self.root / "library":
                raise OSError("Fixture publication failure")
            return original_replace(source, destination)
        values = [{"path": "source.txt", "kind": "file", "data": ""}]
        with patch.object(service.os, "replace", side_effect=fail_publication), self.assertRaises(OSError):
            self.manage("import_entries", targetFolder="nested", entries=values, choices={"nested/source.txt": "overwrite"})
        self.assert_untouched()
        self.assertEqual((self.root / "library/files/nested/source.txt").read_text(), "Saved source")

    def test_macos_known_system_aliases_are_accepted_but_user_links_are_not(self):
        source = self.base / "alias.txt"
        source.write_text("System alias path")
        if Path("/tmp").is_symlink() and source.is_relative_to(Path("/private/tmp")):
            alias = Path("/tmp") / source.relative_to(Path("/private/tmp"))
            result = self.manage("import_paths", targetFolder="", paths=[str(alias)])
            self.assertIn("alias.txt", result["snapshot"]["workspace"]["files"])
        alias_folder = self.base / "user-folder-link"
        alias_folder.symlink_to(self.base, target_is_directory=True)
        with self.assertRaises(ManagementError):
            self.manage("import_paths", targetFolder="", paths=[str(alias_folder / "alias.txt")])

    def test_hidden_template_folders_are_not_silently_dropped(self):
        values = [{"path": ".git/keep", "kind": "file", "data": base64.b64encode(b"hidden").decode()}]
        result = self.manage("import_entries", targetFolder="", entries=values)
        self.assertEqual(result["snapshot"]["workspace"]["files"][".git/keep"], "hidden")
        self.assertEqual(self.call("load")["workspace"]["files"][".git/keep"], "hidden")

    def test_project_import_rejects_non_yaml_as_one_atomic_operation(self):
        entries = [
            {"path": "Good.yaml", "kind": "file", "data": base64.b64encode(b"- file: good").decode()},
            {"path": "Wrong.pdf", "kind": "file", "data": base64.b64encode(b"%PDF").decode()},
        ]
        with self.assertRaises(ManagementError):
            self.manage("import_entries", "projects", targetFolder="", entries=entries)
        self.assert_untouched()

    def test_project_import_uses_semantic_name_collision_for_yaml_extensions(self):
        values = [{"path": "Demo.yml", "kind": "file", "data": base64.b64encode(b"- file: new").decode()}]
        result = self.manage("import_entries", "projects", targetFolder="", entries=values, choices={"Demo.yml": "keep-both"})
        self.assertIn("Demo (2).yml", result["snapshot"]["workspace"]["projects"])

    def test_symlink_imports_and_library_self_import_are_rejected(self):
        source = self.base / "original.txt"
        source.write_text("protected")
        link = self.base / "link.txt"
        link.symlink_to(source)
        folder = self.base / "links"
        folder.mkdir()
        (folder / "linked.txt").symlink_to(source)
        for path in (link, folder, self.root / "library/files/nested", self.base):
            with self.subTest(path=path), self.assertRaises(ManagementError):
                self.manage("import_paths", targetFolder="", paths=[str(path)])
        self.assert_untouched()
        self.assertEqual(source.read_text(), "protected")

    def test_import_validation_is_atomic_for_corrupt_data_and_file_folder_conflicts(self):
        variants = [
            [{"path": "bad", "kind": "file", "data": "not-base64"}],
            [{"path": "../escape", "kind": "folder"}],
            [{"path": "x", "kind": "file", "data": ""}, {"path": "x/y", "kind": "file", "data": ""}],
            [{"path": "x", "kind": "file", "data": ""}, {"path": "x", "kind": "file", "data": ""}],
        ]
        for values in variants:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.manage("import_entries", targetFolder="", entries=values)
        self.assert_untouched()

    def test_import_size_limit_prevents_any_partial_import(self):
        entries = [{"path": "ok.txt", "kind": "file", "data": base64.b64encode(b"123456789").decode()}]
        with patch.object(management, "MAX_IMPORT_BYTES", 8), self.assertRaises(ManagementError) as caught:
            self.manage("import_entries", targetFolder="", entries=entries)
        self.assertEqual(caught.exception.code, "TOO_LARGE")
        self.assert_untouched()

    def test_management_of_draft_only_items_does_not_save_them(self):
        self.session["state"]["workspace"]["files"]["draft-only.txt"] = "Not saved"
        result = self.manage("rename", path="draft-only.txt", destination="draft-renamed.txt")
        self.assertNotIn("draft-renamed.txt", result["snapshot"]["workspace"]["files"])
        self.assertEqual(result["session"]["state"]["workspace"]["files"]["draft-renamed.txt"], "Not saved")
        result = self.manage("duplicate", path="draft-renamed.txt", destination="saved-copy.txt")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["saved-copy.txt"], "Not saved")
        self.assertNotIn("draft-renamed.txt", result["snapshot"]["workspace"]["files"])

    def test_import_into_draft_folder_persists_only_destination_and_import(self):
        self.session["state"]["workspace"]["folders"].append("draft/folder")
        self.session["state"]["workspace"]["files"]["draft/other.txt"] = "Not saved"
        result = self.manage("import_entries", targetFolder="draft/folder", entries=[{"path": "x", "kind": "file", "data": ""}])
        self.assertIn("draft/folder/x", result["snapshot"]["workspace"]["files"])
        self.assertNotIn("draft/other.txt", result["snapshot"]["workspace"]["files"])
        self.assertTrue(result["session"]["dirty"])

    def test_nondestructive_operations_do_not_accumulate_full_library_backups(self):
        self.manage("create_folder", destination="new")
        self.manage("create_file", destination="new/a.txt", content="a")
        self.manage("duplicate", path="new/a.txt", destination="new/b.txt")
        self.manage("import_entries", targetFolder="new", entries=[{"path": "c.txt", "kind": "file", "data": ""}])
        self.assertFalse((self.root / "backups").exists())
        self.assertFalse(list(self.root.glob(".session-*")))
        self.assertFalse(list(self.root.glob(".previous-*")))
        self.manage("rename", path="new/a.txt", destination="new/d.txt")
        self.assertEqual(len(list((self.root / "backups").iterdir())), 1)
        self.manage("move", path="new/d.txt", destination="d.txt")
        self.assertEqual(len(list((self.root / "backups").iterdir())), 2)
        self.manage("delete", path="new")
        self.assertEqual(len(list((self.root / "backups").iterdir())), 3)

    def test_crash_before_publication_restores_latest_submitted_draft(self):
        for old_moved in (False, True):
            with self.subTest(old_moved=old_moved):
                self.call("session", state=self.session)
                latest = deepcopy(self.session)
                latest["state"]["workspace"]["files"]["nested/source.txt"] = "Keystrokes newer than autosave"
                stage = self.root / ".stage-interrupted"
                stage.mkdir()
                backup = self.root / ".previous-interrupted"
                previous = self.root / ".session-previous"
                pending = self.root / ".session-next"
                previous.write_text(json.dumps(latest))
                pending.write_text(json.dumps({**latest, "baseRevision": "not-installed"}))
                if old_moved:
                    self.service.current.rename(backup)
                self.service.journal.write_text(json.dumps({"stage": stage.name, "backup": backup.name,
                    "previous_session": previous.name, "next_session": pending.name, "keep_backup": True}))
                recovered = self.call("load")
                self.assertEqual(recovered["workspace"], self.snapshot["workspace"])
                self.assertEqual(recovered["session"], latest)
                self.assertFalse(stage.exists())
                self.assertFalse(previous.exists())
                self.assertFalse(pending.exists())

    def test_rollback_session_failure_keeps_staged_draft_for_retry(self):
        stage = self.root / ".stage-interrupted"
        stage.mkdir()
        previous, pending = self.root / ".session-previous", self.root / ".session-next"
        latest = deepcopy(self.session)
        latest["state"]["workspace"]["files"]["nested/source.txt"] = "Newest draft"
        previous.write_text(json.dumps(latest))
        pending.write_text(json.dumps(latest))
        self.service.journal.write_text(json.dumps({"stage": stage.name, "backup": ".previous-interrupted",
            "previous_session": previous.name, "next_session": pending.name}))
        original = service.atomic_write
        def fail(path, value):
            if path == self.service.session_path:
                raise OSError("cannot restore session yet")
            return original(path, value)
        with patch.object(service, "atomic_write", side_effect=fail), self.assertRaises(OSError):
            self.call("load")
        self.assertTrue(stage.exists())
        self.assertTrue(previous.exists())
        self.assertTrue(self.service.journal.exists())
        self.assertEqual(self.call("load")["session"], latest)

    def test_session_install_failure_recovers_new_paths_and_unsaved_drafts_together(self):
        self.session["state"]["workspace"]["files"]["nested/source.txt"] = "Precious draft"
        original = service.atomic_write
        def fail(path, payload):
            if path == self.service.session_path:
                raise OSError("session volume unavailable")
            return original(path, payload)
        with patch.object(service, "atomic_write", side_effect=fail):
            with self.assertRaises(OSError):
                self.manage("rename", path="nested", destination="renamed")
            self.assertTrue(self.service.journal.exists())
            with self.assertRaises(OSError):
                self.call("load")
        recovered = self.call("load")
        self.assertIn("renamed/source.txt", recovered["workspace"]["files"])
        self.assertNotIn("nested/source.txt", recovered["workspace"]["files"])
        self.assertEqual(recovered["session"]["state"]["workspace"]["files"]["renamed/source.txt"], "Precious draft")
        self.assertEqual(recovered["session"]["baseRevision"], recovered["revision"])
        self.assertFalse(self.service.journal.exists())
        self.assertFalse(list(self.root.glob(".session-*")))

    def test_failed_archive_blocks_session_replacement_and_recovers(self):
        self.call("session", state=self.session)
        original = service.atomic_write
        def fail(path, payload):
            if path.name == "recovered-session.json":
                raise OSError("archive failed")
            return original(path, payload)
        with patch.object(service, "atomic_write", side_effect=fail):
            with self.assertRaises(OSError):
                self.manage("delete", path="nested")
            self.assertEqual(json.loads(self.service.session_path.read_text()), self.session)
        recovered = self.call("load")
        self.assertNotIn("nested/source.txt", recovered["session"]["state"]["workspace"]["files"])
        archived = next((self.root / "backups").glob("*/recovered-session.json"))
        self.assertEqual(json.loads(archived.read_text()), self.session)

    def test_staging_failure_preserves_existing_session_and_library(self):
        self.call("session", state=self.session)
        original = service.atomic_write
        def fail(path, payload):
            if path.name.startswith(".session-"):
                raise OSError("disk full")
            return original(path, payload)
        with patch.object(service, "atomic_write", side_effect=fail), self.assertRaises(OSError):
            self.manage("rename", path="nested", destination="renamed")
        self.assert_untouched()
        self.assertEqual(self.call("load")["session"], self.session)
        self.assertFalse(list(self.root.glob(".session-*")))

    def test_failed_directory_swap_preserves_old_session_and_cleans_staging(self):
        self.call("session", state=self.session)
        original = service.os.replace
        def fail(source, destination):
            if Path(source).name.startswith(".stage-") and Path(destination) == self.service.current:
                raise OSError("cannot install stage")
            return original(source, destination)
        with patch.object(service.os, "replace", side_effect=fail), self.assertRaises(OSError):
            self.manage("rename", path="nested", destination="renamed")
        self.assert_untouched()
        self.assertEqual(self.call("load")["session"], self.session)
        self.assertFalse(list(self.root.glob(".session-*")))

    def test_rollback_cleanup_crash_never_reinterprets_old_library_as_committed(self):
        stage = self.root / ".stage-interrupted"
        stage.mkdir()
        previous, pending = self.root / ".session-previous", self.root / ".session-next"
        latest = deepcopy(self.session)
        latest["state"]["workspace"]["files"]["nested/source.txt"] = "Latest old-path draft"
        previous.write_text(json.dumps(latest))
        future = deepcopy(latest)
        future["state"]["workspace"]["files"]["new.txt"] = future["state"]["workspace"]["files"].pop("nested/source.txt")
        future["baseRevision"] = "not-installed"
        pending.write_text(json.dumps(future))
        self.service.journal.write_text(json.dumps({"stage": stage.name, "backup": ".previous-interrupted",
            "previous_session": previous.name, "next_session": pending.name}))
        unlink = Path.unlink
        def fail(path, *args, **kwargs):
            if path == self.service.journal:
                raise OSError("crash before journal removal")
            return unlink(path, *args, **kwargs)
        with patch.object(Path, "unlink", fail), self.assertRaises(OSError):
            self.call("load")
        self.assertTrue(stage.exists())
        recovered = self.call("load")
        self.assertEqual(recovered["session"], latest)
        self.assertEqual(recovered["workspace"], self.snapshot["workspace"])
        self.assertFalse(stage.exists())

    def test_failed_swap_and_failed_rollback_keep_stage_until_restart(self):
        replace = service.os.replace
        def fail(source, destination):
            if Path(destination) == self.service.current and Path(source).name.startswith((".stage-", ".previous-")):
                raise OSError("volume temporarily unavailable")
            return replace(source, destination)
        self.session["state"]["workspace"]["files"]["nested/source.txt"] = "Latest submitted draft"
        with patch.object(service.os, "replace", side_effect=fail), self.assertRaises(OSError):
            self.manage("rename", path="nested/source.txt", destination="new.txt")
        self.assertTrue(list(self.root.glob(".stage-*")))
        recovered = self.call("load")
        self.assertEqual(recovered["workspace"], self.snapshot["workspace"])
        self.assertEqual(recovered["session"]["state"]["workspace"]["files"]["nested/source.txt"], "Latest submitted draft")
        self.assertFalse(list(self.root.glob(".stage-*")))

    def test_pending_new_session_is_validated_before_replacement(self):
        self.call("session", state=self.session)
        backup = self.root / ".previous-interrupted"
        backup.mkdir()
        previous, pending = self.root / ".session-previous", self.root / ".session-next"
        previous.write_text(json.dumps(self.session))
        pending.write_text(json.dumps({"version": 1, "baseRevision": "bad", "state": {"workspace": {"files": {"../escape": "no"}}}}))
        self.service.journal.write_text(json.dumps({"stage": ".stage-installed", "backup": backup.name,
            "previous_session": previous.name, "next_session": pending.name}))
        with self.assertRaises(ValueError):
            self.call("load")
        self.assertEqual(json.loads(self.service.session_path.read_text()), self.session)
        self.assertTrue(previous.exists())
        self.assertTrue(pending.exists())
        self.service.journal.unlink()

    def test_completed_management_marker_distinguishes_draft_only_success(self):
        self.session["managementId"] = "unique-operation"
        self.session["state"]["workspace"]["files"]["draft.txt"] = "Unrelated to disk"
        before = self.snapshot["revision"]
        result = self.manage("rename", path="draft.txt", destination="draft-renamed.txt")
        self.assertEqual(result["session"]["completedManagementId"], "unique-operation")
        self.assertEqual(result["snapshot"]["revision"], before)
        archived = next((self.root / "backups").glob("*/recovered-session.json"))
        self.assertNotIn("completedManagementId", json.loads(archived.read_text()))

    def test_binary_extension_changes_match_disk_and_draft_categories(self):
        self.manage("create_file", destination="document.txt", content="%PDF-ASCII")
        result = self.manage("rename", path="document.txt", destination="document.pdf")
        self.assertIn("document.pdf", result["snapshot"]["workspace"]["binaryFiles"])
        self.assertEqual(result["snapshot"]["workspace"], result["session"]["state"]["workspace"])
        self.assertFalse(result["session"]["dirty"])
        result = self.manage("rename", path="document.pdf", destination="document.txt")
        self.assertEqual(result["snapshot"]["workspace"]["files"]["document.txt"], "%PDF-ASCII")
        self.assertEqual(result["snapshot"]["workspace"], result["session"]["state"]["workspace"])
        self.assertFalse(result["session"]["dirty"])

    def test_case_and_unicode_equivalent_references_follow_mac_rename(self):
        self.manage("create_folder", destination="Café")
        self.manage("create_file", destination="Café/source.txt", content="text")
        self.session["state"]["workspace"]["projects"]["Demo.yaml"] = "- file_template: 'CAFE\u0301/SOURCE.TXT' # keep\n"
        result = self.manage("rename", path="Café", destination="Renamed")
        self.assertEqual(result["session"]["state"]["workspace"]["projects"]["Demo.yaml"], "- file_template: 'Renamed/SOURCE.TXT' # keep\n")
        result = self.manage("rename", path="Renamed/source.txt", destination="final.txt")
        self.assertIn("'final.txt' # keep", result["session"]["state"]["workspace"]["projects"]["Demo.yaml"])
        self.session["state"]["workspace"]["projects"]["Caller.yaml"] = "- project_template: GROUP/INCLUDED.YAML\n"
        result = self.manage("rename", "projects", path="group/Included.yaml", destination="final.yml")
        self.assertEqual(result["session"]["state"]["workspace"]["projects"]["Caller.yaml"], "- project_template: final.yml\n")

    def test_inconsistent_journal_flags_never_clear_or_delete_recovery_data(self):
        self.call("session", state=self.session)
        for flags in ({"clear_session": True, "keep_backup": False}, {"clear_session": "yes", "keep_backup": True},
                      {"keep_backup": 1}, {"clear_session": True, "keep_backup": True, "next_session": ".session-next", "previous_session": ".session-old"},
                      {"next_session": ".session-same", "previous_session": ".session-same"}):
            self.service.journal.write_text(json.dumps({"stage": ".stage-fake", "backup": ".previous-fake", **flags}))
            with self.subTest(flags=flags), self.assertRaises(ServiceError):
                self.call("load")
            self.assertEqual(json.loads(self.service.session_path.read_text()), self.session)
            self.service.journal.unlink()
        self.assert_untouched()

    def test_invalid_pending_session_path_is_rejected_without_following_links(self):
        for name in ("../outside", "session.json", ".session-linked"):
            link = self.root / ".session-linked"
            if name == link.name:
                link.symlink_to(self.base)
            self.service.journal.write_text(json.dumps({"stage": ".stage-test", "backup": ".previous-test", "next_session": name, "previous_session": ".session-old"}))
            with self.subTest(name=name), self.assertRaises(ServiceError):
                self.call("load")
            self.service.journal.unlink()
            link.unlink(missing_ok=True)
        self.assert_untouched()


if __name__ == "__main__":
    unittest.main(verbosity=2)
