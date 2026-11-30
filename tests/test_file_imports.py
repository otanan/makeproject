"""Finder imports use isolated libraries and leave source files untouched."""

import os
from pathlib import Path
from unittest.mock import patch

from makeproject import file_imports, library
from test_library import StorageTestCase


class FileImportTests(StorageTestCase):
    def source(self, name="example.txt", content=b"example"):
        incoming = self.base / "incoming"
        incoming.mkdir(exist_ok=True)
        path = incoming / name
        path.write_bytes(content)
        return path

    def assert_no_staging_files(self):
        self.assertEqual(list(self.files.rglob(".makeproject-import-*")), [])

    def test_import_to_root_preserves_binary_source_and_executable_mode(self):
        content = bytes(range(256)) * 8193
        source = self.source("drawing.png", content)
        source.chmod(0o751)
        name = file_imports.import_file(source)
        self.assertEqual(name, "drawing.png")
        self.assertEqual((self.files / name).read_bytes(), content)
        self.assertEqual(source.read_bytes(), content)
        self.assertEqual((self.files / name).stat().st_mode & 0o777, 0o751)
        self.assert_no_staging_files()

    def test_import_to_nested_folder_refreshes_inventory(self):
        destination = self.files / "assets" / "figures"
        destination.mkdir(parents=True)
        library._inventory(self.files)
        name = file_imports.import_file(self.source("figure.svg"), "assets/figures")
        self.assertEqual(name, "assets/figures/figure.svg")
        self.assertEqual((self.files / name).read_bytes(), b"example")
        self.assertIn(name, library._inventory(self.files)[0])

    def test_collisions_with_files_and_directories_keep_every_entry(self):
        (self.files / "paper.pdf").write_bytes(b"original")
        (self.files / "paper (2).pdf").mkdir()
        name = file_imports.import_file(self.source("paper.pdf", b"new"))
        self.assertEqual(name, "paper (3).pdf")
        self.assertEqual((self.files / "paper.pdf").read_bytes(), b"original")
        self.assertTrue((self.files / "paper (2).pdf").is_dir())
        self.assertEqual((self.files / name).read_bytes(), b"new")

    def test_collision_created_during_publication_is_not_overwritten(self):
        original_link = os.link
        attempts = []

        def concurrent_link(source, destination):
            attempts.append(destination)
            if len(attempts) == 1:
                destination.write_bytes(b"created concurrently")
            original_link(source, destination)

        with patch.object(file_imports.os, "link", side_effect=concurrent_link):
            name = file_imports.import_file(self.source())
        self.assertEqual(name, "example (2).txt")
        self.assertEqual((self.files / "example.txt").read_bytes(), b"created concurrently")
        self.assertEqual((self.files / name).read_bytes(), b"example")
        self.assert_no_staging_files()

    def test_dotfiles_are_supported(self):
        source = self.source(".gitignore", b"build/")
        self.assertEqual(file_imports.import_file(source), ".gitignore")
        self.assertEqual(file_imports.import_file(source), ".gitignore (2)")

    def test_same_file_in_destination_is_unchanged(self):
        folder = self.files / "nested"
        folder.mkdir()
        source = folder / "example.txt"
        source.write_bytes(b"existing")
        inode = source.stat().st_ino
        self.assertEqual(file_imports.import_file(source, "nested"), "nested/example.txt")
        self.assertEqual(source.stat().st_ino, inode)
        self.assertEqual(list(folder.iterdir()), [source])
        self.assertEqual(source.read_bytes(), b"existing")

    def test_source_symlink_copies_contents_as_regular_file(self):
        source = self.source("original.txt")
        alias = source.with_name("alias.txt")
        alias.symlink_to(source)
        name = file_imports.import_file(alias)
        self.assertFalse((self.files / name).is_symlink())
        self.assertEqual((self.files / name).read_bytes(), b"example")
        self.assertTrue(alias.is_symlink())

    def test_existing_destination_symlink_is_not_followed(self):
        source = self.source()
        outside = source.with_name("outside.txt")
        outside.write_bytes(b"leave me")
        (self.files / source.name).symlink_to(outside)
        self.assertEqual(file_imports.import_file(source), "example (2).txt")
        self.assertEqual(outside.read_bytes(), b"leave me")

    def test_existing_symlink_to_source_does_not_count_as_imported_file(self):
        source = self.source()
        (self.files / source.name).symlink_to(source)
        name = file_imports.import_file(source)
        self.assertEqual(name, "example (2).txt")
        self.assertFalse((self.files / name).is_symlink())
        self.assertEqual((self.files / name).read_bytes(), b"example")

    def test_rejects_traversal_absolute_and_ignored_destinations(self):
        source = self.source()
        (self.files / ".git").mkdir()
        for folder in ("../outside", str(self.base), "assets/../../outside", ".git"):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                file_imports.import_file(source, folder)
        self.assert_no_staging_files()

    def test_rejects_destination_symlink_escaping_library(self):
        source = self.source()
        (self.files / "outside").symlink_to(source.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            file_imports.import_file(source, "outside")
        self.assertEqual(list(source.parent.iterdir()), [source])

    def test_rejects_folders_missing_sources_and_ignored_filenames(self):
        source = self.source(".DS_Store")
        for path in (source, source.parent, source.with_name("missing")):
            with self.subTest(path=path), self.assertRaises(ValueError):
                file_imports.import_file(path)
        self.assert_no_staging_files()

    def test_rejects_reserved_staging_prefix_for_direct_imports(self):
        source = self.source(".makeproject-import-example")
        with self.assertRaisesRegex(ValueError, "filename"):
            file_imports.import_path(source)
        self.assertEqual(list(self.files.iterdir()), [])

    def test_rejects_missing_or_file_destination(self):
        source = self.source()
        (self.files / "file.txt").write_text("not a folder")
        for folder in ("missing", "file.txt"):
            with self.subTest(folder=folder), self.assertRaises(OSError):
                file_imports.import_file(source, folder)

    def test_failed_copy_removes_partial_staging_file(self):
        source = self.source()

        def failing_copy(incoming, staged, length):
            staged.write(b"partial")
            raise OSError("Disk full")

        with patch.object(file_imports.shutil, "copyfileobj", side_effect=failing_copy):
            with self.assertRaises(OSError):
                file_imports.import_file(source)
        self.assertEqual(list(self.files.iterdir()), [])
        self.assertEqual(source.read_bytes(), b"example")

    def test_failed_publication_removes_staging_file(self):
        source = self.source()
        with patch.object(file_imports.os, "link", side_effect=OSError("Disk error")):
            with self.assertRaises(OSError):
                file_imports.import_file(source)
        self.assertEqual(list(self.files.iterdir()), [])
        self.assertEqual(source.read_bytes(), b"example")

    def folder_source(self, name="assets"):
        source = self.base / "incoming" / name
        source.mkdir(parents=True)
        (source / "empty").mkdir()
        (source / "nested").mkdir()
        (source / "nested" / "image.png").write_bytes(bytes(range(256)))
        (source / "script.py").write_bytes(b"print('hello')")
        (source / "script.py").chmod(0o751)
        return source

    def test_import_path_also_accepts_files(self):
        name = file_imports.import_path(self.source())
        self.assertEqual(name, "example.txt")
        self.assertEqual((self.files / name).read_bytes(), b"example")

    def test_import_folder_preserves_nested_empty_and_binary_contents(self):
        source = self.folder_source()
        (self.files / "preamble").mkdir()
        name = file_imports.import_path(source, "preamble")
        self.assertEqual(name, "preamble/assets")
        imported = self.files / name
        self.assertTrue((imported / "empty").is_dir())
        self.assertEqual((imported / "nested/image.png").read_bytes(), bytes(range(256)))
        self.assertEqual((imported / "script.py").stat().st_mode & 0o777, 0o751)
        self.assertEqual((source / "nested/image.png").read_bytes(), bytes(range(256)))
        self.assertEqual((source / "script.py").stat().st_mode & 0o777, 0o751)
        self.assert_no_staging_files()

    def test_folder_collision_keeps_whole_folder_name_and_existing_contents(self):
        source = self.folder_source("assets.v1")
        existing = self.files / source.name
        existing.mkdir()
        (existing / "keep.txt").write_text("keep")
        (self.files / "assets.v1 (2)").write_text("also keep")
        name = file_imports.import_path(source)
        self.assertEqual(name, "assets.v1 (3)")
        self.assertEqual(list(existing.iterdir()), [existing / "keep.txt"])
        self.assertEqual((self.files / "assets.v1 (2)").read_text(), "also keep")

    def test_folder_collision_during_publication_does_not_replace_empty_folder(self):
        source = self.folder_source()
        original_publish = file_imports._publish_directory
        attempts = []

        def concurrent_publish(staged, destination):
            attempts.append(destination)
            if len(attempts) == 1:
                destination.mkdir()
            original_publish(staged, destination)

        with patch.object(file_imports, "_publish_directory", side_effect=concurrent_publish):
            name = file_imports.import_path(source)
        self.assertEqual(name, "assets (2)")
        self.assertEqual(list((self.files / "assets").iterdir()), [])
        self.assertTrue((self.files / name / "nested/image.png").is_file())
        self.assert_no_staging_files()

    def test_same_folder_in_destination_is_unchanged(self):
        source = self.files / "existing"
        source.mkdir()
        (source / "file.txt").write_text("keep")
        inode = source.stat().st_ino
        self.assertEqual(file_imports.import_path(source), "existing")
        self.assertEqual(source.stat().st_ino, inode)
        self.assertEqual(list(self.files.iterdir()), [source])

    def test_rejects_folder_into_itself_descendant_or_library_into_itself(self):
        source = self.files / "existing"
        (source / "nested").mkdir(parents=True)
        for dropped, folder in ((source, "existing"), (source, "existing/nested"),
                                (self.files, None), (self.base, None)):
            with self.subTest(source=dropped, folder=folder), self.assertRaises(ValueError):
                file_imports.import_path(dropped, folder)
        self.assert_no_staging_files()

    def test_folder_import_preserves_os_metadata_and_vcs_directories(self):
        source = self.folder_source()
        (source / ".DS_Store").write_bytes(b"finder")
        (source / ".git").mkdir()
        (source / ".git/config").write_text("repo")
        (source / ".gitignore").write_text("build/")
        name = file_imports.import_path(source)
        self.assertEqual((self.files / name / ".DS_Store").read_bytes(), b"finder")
        self.assertEqual((self.files / name / ".git/config").read_text(), "repo")
        self.assertEqual((self.files / name / ".gitignore").read_text(), "build/")
        self.assertTrue((source / ".git/config").exists())

    def test_folder_import_rejects_symlinks_without_copying_external_contents(self):
        source = self.folder_source()
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "private.txt").write_text("external")
        (source / "alias").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symbolic links"):
            file_imports.import_path(source)
        self.assertEqual(list(self.files.iterdir()), [])
        self.assertEqual((outside / "private.txt").read_text(), "external")
        self.assertTrue((source / "alias").is_symlink())

    def test_folder_import_rejects_symlink_root(self):
        source = self.folder_source()
        alias = source.with_name("alias")
        alias.symlink_to(source, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            file_imports.import_path(alias)
        self.assertEqual(list(self.files.iterdir()), [])

    def test_folder_copy_failure_removes_all_staging(self):
        source = self.folder_source()
        with patch.object(file_imports, "_copy_tree_file", side_effect=OSError("Disk full")):
            with self.assertRaises(OSError):
                file_imports.import_path(source)
        self.assertEqual(list(self.files.iterdir()), [])
        self.assertEqual((source / "nested/image.png").read_bytes(), bytes(range(256)))

    def test_folder_publication_failure_removes_all_staging(self):
        source = self.folder_source()
        with patch.object(file_imports, "_publish_directory", side_effect=OSError("Disk error")):
            with self.assertRaises(OSError):
                file_imports.import_path(source)
        self.assertEqual(list(self.files.iterdir()), [])
        self.assertEqual((source / "nested/image.png").read_bytes(), bytes(range(256)))

    def test_inventory_refresh_during_file_import_hides_staging(self):
        destination = self.files / "target"
        destination.mkdir()
        (destination / "kept.txt").write_text("keep")
        library._inventory(self.files)
        original_copy = file_imports._copy_contents

        def copy_and_refresh(source, outgoing):
            original_copy(source, outgoing)
            names, folders = library._inventory(self.files)
            self.assertEqual(names, ["target/kept.txt"])
            self.assertEqual(folders, ["target"])
            self.assertEqual(library.get_file_templates_in_folder("target"),
                             ["target/kept.txt"])

        with patch.object(file_imports, "_copy_contents", side_effect=copy_and_refresh):
            name = file_imports.import_path(self.source(), "target")
        self.assertEqual(name, "target/example.txt")
        self.assertIn(name, library._inventory(self.files)[0])

    def test_inventory_refresh_during_folder_import_hides_entire_staged_tree(self):
        destination = self.files / "target"
        destination.mkdir()
        (destination / "kept.txt").write_text("keep")
        library._inventory(self.files)
        original_publish = file_imports._publish_directory

        def refresh_and_publish(staged, candidate):
            names, folders = library._inventory(self.files)
            self.assertEqual(names, ["target/kept.txt"])
            self.assertEqual(folders, ["target"])
            self.assertEqual(library.get_file_templates_in_folder("target"),
                             ["target/kept.txt"])
            original_publish(staged, candidate)

        with patch.object(file_imports, "_publish_directory", side_effect=refresh_and_publish):
            name = file_imports.import_path(self.folder_source(), "target")
        self.assertEqual(name, "target/assets")
        self.assertIn("target/assets/nested/image.png", library._inventory(self.files)[0])
