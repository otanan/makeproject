"""Moving folders preserves their subtree and never merges two folders."""

from pathlib import Path
from unittest.mock import patch

from makeproject import library
from test_library import StorageTestCase


class FolderMoveTests(StorageTestCase):
    def libraries(self):
        return (
            (self.files, library.move_file_template_folder, library.list_file_template_folders,
             library.list_file_template_names, "asset.dat", "asset.dat"),
            (self.projects, library.move_project_template_folder, library.list_project_template_folders,
             library.list_project_templates, "project.yaml", "project"),
        )

    def seed(self, base, filename):
        source = base / "outer" / "source"
        (source / "nested" / "empty").mkdir(parents=True)
        file = source / "nested" / filename
        file.write_bytes(b"payload\x00\xff")
        file.chmod(0o640)
        (base / "destination" / "inner").mkdir(parents=True)
        return source, file

    def test_move_into_nested_folder_preserves_bytes_modes_empty_folders_and_inventory(self):
        for base, move, folders, names, filename, template_name in self.libraries():
            with self.subTest(library=base.name):
                source, file = self.seed(base, filename)
                old_inode = file.stat().st_ino
                self.assertIn("outer/source", folders())
                self.assertIn(f"outer/source/nested/{template_name}", names())
                self.assertEqual(move("outer/source", "destination/inner"), "destination/inner/source")
                target = base / "destination/inner/source"
                self.assertFalse(source.exists())
                self.assertTrue((base / "outer").is_dir())
                self.assertTrue((target / "nested/empty").is_dir())
                moved = target / "nested" / filename
                self.assertEqual(moved.read_bytes(), b"payload\x00\xff")
                self.assertEqual(moved.stat().st_mode & 0o777, 0o640)
                self.assertEqual(moved.stat().st_ino, old_inode)
                self.assertNotIn("outer/source", folders())
                self.assertIn(f"destination/inner/source/nested/{template_name}", names())

    def test_move_to_root_and_same_parent_are_supported(self):
        for base, move, _, _, filename, _ in self.libraries():
            with self.subTest(library=base.name):
                self.seed(base, filename)
                self.assertEqual(move("outer/source", "outer"), "outer/source")
                self.assertEqual(move("outer/source", None), "source")
                self.assertTrue((base / "source/nested/empty").is_dir())
                self.assertEqual(move("source", None), "source")

    def test_self_descendant_missing_and_escaping_destinations_are_rejected(self):
        for base, move, _, _, filename, _ in self.libraries():
            with self.subTest(library=base.name):
                source, file = self.seed(base, filename)
                for parent in ("outer/source", "outer/source/nested", "missing", "../outside", str(self.base), "", "."):
                    with self.subTest(parent=parent):
                        self.assertIsNone(move("outer/source", parent))
                        self.assertTrue(source.is_dir())
                        self.assertEqual(file.read_bytes(), b"payload\x00\xff")
                for name in ("", ".", "../outside", str(source), "missing", f"outer/source/nested/{filename}"):
                    with self.subTest(source=name):
                        self.assertIsNone(move(name, None))

    def test_existing_directory_file_and_dangling_symlink_are_not_overwritten(self):
        for base, move, _, _, filename, _ in self.libraries():
            with self.subTest(library=base.name):
                source, file = self.seed(base, filename)
                for collision in ("directory", "file", "symlink"):
                    destination = base / collision
                    destination.mkdir()
                    occupied = destination / "source"
                    if collision == "directory":
                        occupied.mkdir()
                    elif collision == "file":
                        occupied.write_text("keep")
                    else:
                        occupied.symlink_to(destination / "missing")
                    self.assertIsNone(move("outer/source", collision))
                    self.assertTrue(source.is_dir())
                    self.assertEqual(file.read_bytes(), b"payload\x00\xff")
                    if collision == "file":
                        self.assertEqual(occupied.read_text(), "keep")
                    elif collision == "symlink":
                        self.assertTrue(occupied.is_symlink())
                    else:
                        self.assertEqual(list(occupied.iterdir()), [])

    def test_external_and_self_alias_symlinks_cannot_redirect_the_move(self):
        outside = self.base / "outside"
        outside.mkdir()
        for base, move, _, _, filename, _ in self.libraries():
            with self.subTest(library=base.name):
                source, file = self.seed(base, filename)
                (base / "external").symlink_to(outside, target_is_directory=True)
                (base / "alias").symlink_to(source, target_is_directory=True)
                self.assertIsNone(move("outer/source", "external"))
                self.assertIsNone(move("external", "destination"))
                self.assertIsNone(move("alias", "destination"))
                self.assertIsNone(move("outer/source", "alias/nested"))
                self.assertEqual(file.read_bytes(), b"payload\x00\xff")
                self.assertEqual(list(outside.iterdir()), [])

    def test_failed_rename_keeps_source_and_does_not_create_partial_destination(self):
        for base, move, _, _, filename, _ in self.libraries():
            with self.subTest(library=base.name):
                source, file = self.seed(base, filename)
                with patch.object(Path, "rename", side_effect=OSError("read-only destination")):
                    self.assertIsNone(move("outer/source", "destination"))
                self.assertTrue(source.is_dir())
                self.assertEqual(file.read_bytes(), b"payload\x00\xff")
                self.assertFalse((base / "destination/source").exists())
