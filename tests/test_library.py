"""Persistence regressions use isolated storage, never the user's library."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from makeproject import library


class StorageTestCase(unittest.TestCase):
    def setUp(self):
        self.storage = tempfile.TemporaryDirectory()
        self.addCleanup(self.storage.cleanup)
        self.base = Path(self.storage.name)
        self.projects = self.base / "projects"
        self.files = self.base / "files"
        for name, value in {
            "APP_SUPPORT_DIR": self.base,
            "UPDATES_DIR": self.base / "updates",
            "PREFERENCES_PATH": self.base / "preferences.yaml",
            "CUSTOM_TOKENS_PATH": self.base / "tokens.yaml",
            "DEFAULT_PROJECT_TEMPLATES_DIR": self.projects,
            "DEFAULT_FILE_TEMPLATES_DIR": self.files,
        }.items():
            patcher = patch.object(library, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        library._preferences_cache = None
        library._preferences_mtime = None
        library._template_content_cache.clear()
        library._template_content_mtimes.clear()
        library._invalidate_template_cache()
        library.ensure_directories()


class LibraryTestCase(StorageTestCase):
    def test_binary_save_rename_preserves_bytes_and_permissions(self):
        content = b"\x89PNG\r\n\x00\xff"
        library.save_file_template("images/logo.png", content)
        source = self.files / "images/logo.png"
        source.chmod(0o640)
        self.assertTrue(library.rename_file_template("images/logo.png", "images/new.png"))
        self.assertFalse(source.exists())
        self.assertEqual(library.get_file_template("images/new.png"), content)
        self.assertEqual((self.files / "images/new.png").stat().st_mode & 0o777, 0o640)

    def test_rename_collision_preserves_both_files(self):
        library.save_file_template("a.txt", "first")
        library.save_file_template("b.txt", "second")
        self.assertFalse(library.rename_file_template("a.txt", "b.txt"))
        self.assertEqual(library.get_file_template("a.txt"), "first")
        self.assertEqual(library.get_file_template("b.txt"), "second")

    def test_atomic_write_failure_retains_original(self):
        library.save_file_template("a.txt", "original")
        with patch.object(library.os, "replace", side_effect=OSError("disk failure")):
            with self.assertRaises(OSError):
                library.save_file_template("a.txt", "new contents")
        self.assertEqual((self.files / "a.txt").read_text(), "original")
        self.assertEqual(list(self.files.glob(".makeproject-*")), [])

    def test_binary_content_detection_even_when_utf8_decodable(self):
        library.save_file_template("paper.pdf", b"%PDF-1.4 plain ASCII")
        library.save_file_template("unknown.dat", b"hello\x00world")
        self.assertIsInstance(library.get_file_template("paper.pdf"), bytes)
        self.assertIsInstance(library.get_file_template("unknown.dat"), bytes)

    def test_inventory_refreshes_names_and_folders_together(self):
        library.save_project_template("first", "[]")
        self.assertEqual(library.list_project_template_folders(), [])
        self.assertEqual(library.list_project_templates(), ["first"])
        (self.projects / "new").mkdir()
        (self.projects / "new/second.yaml").write_text("[]")
        self.assertEqual(library.list_project_templates(), ["first", "new/second"])
        self.assertEqual(library.list_project_template_folders(), ["new"])
        (self.projects / "new/third.yaml").write_text("[]")
        self.assertEqual(library.list_project_templates(), ["first", "new/second", "new/third"])

    def test_warm_inventory_does_not_stat_every_file(self):
        for index in range(50):
            (self.projects / f"{index}.yaml").write_text("[]")
        library._inventory(self.projects, projects=True)
        original_stat = Path.stat
        file_stats = []

        def record(path, *args, **kwargs):
            if path.suffix == ".yaml":
                file_stats.append(path)
            return original_stat(path, *args, **kwargs)

        with patch.object(Path, "stat", record):
            library._inventory(self.projects, projects=True)
        self.assertEqual(file_stats, [])

    def test_content_cache_does_not_cross_storage_roots(self):
        library.save_project_template("same", "first")
        self.assertEqual(library.load_project_template("same"), "first")
        original_stamp = (self.projects / "same.yaml").stat().st_mtime_ns
        other = self.base / "other"
        other.mkdir()
        (other / "same.yaml").write_text("other")
        os.utime(other / "same.yaml", ns=(original_stamp, original_stamp))
        with patch.object(library, "get_project_templates_dir", return_value=other):
            self.assertEqual(library.load_project_template("same"), "other")

    def test_read_during_save_never_caches_old_content_under_new_signature(self):
        library.save_project_template("race", "before")
        library._template_content_cache.clear()
        original_read = Path.read_text
        target = self.projects / "race.yaml"

        def concurrent_save(path, *args, **kwargs):
            text = original_read(path, *args, **kwargs)
            if path == target:
                library.save_project_template("race", "after")
            return text

        with patch.object(Path, "read_text", concurrent_save):
            self.assertEqual(library.load_project_template("race"), "before")
        self.assertEqual(library.load_project_template("race"), "after")

    def test_folder_operations_reject_escape_paths(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep")
        for delete in (library.delete_file_template_folder, library.delete_project_template_folder):
            self.assertFalse(delete("../outside"))
            self.assertFalse(delete(str(outside)))
        (self.files / "shortcut").symlink_to(outside, target_is_directory=True)
        self.assertIsNone(library.get_file_template_path("shortcut/keep.txt"))
        self.assertFalse(library.delete_file_template_folder("shortcut"))
        self.assertTrue((outside / "keep.txt").exists())

    def test_preferences_do_not_share_nested_mutable_values(self):
        library.save_preferences({"folders": {"one": True}})
        first = library.load_preferences()
        first["folders"]["one"] = False
        self.assertTrue(library.load_preferences()["folders"]["one"])

    def test_deleting_last_file_keeps_explicit_folder(self):
        library.save_file_template("folder/a.txt", "")
        self.assertTrue(library.delete_file_template("folder/a.txt"))
        self.assertEqual(library.list_file_template_folders(), ["folder"])


if __name__ == "__main__":
    unittest.main()
