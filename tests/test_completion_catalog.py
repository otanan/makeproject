"""Completion suggestions use names only and isolated test libraries."""

from unittest.mock import patch

from makeproject import library
from makeproject.completion_catalog import CompletionCatalog
from test_library import StorageTestCase


class CompletionCatalogTests(StorageTestCase):
    def test_snapshot_contains_sorted_files_projects_tokens_and_nested_empty_folders(self):
        library.save_file_template("Typst/slides/presentation.typ", "body")
        library.save_file_template("apple.py", "body")
        (self.files / "Typst/empty/deeper").mkdir(parents=True)
        library.save_project_template("Talk", "[]")
        library.save_project_template("Research/article", "[]")
        library.save_custom_tokens({"Venue": "Conference", "author": "Example"})

        data = CompletionCatalog().snapshot()
        self.assertEqual(data, {
            "file_templates": ("apple.py", "Typst/slides/presentation.typ"),
            "folders": ("Typst", "Typst/empty", "Typst/empty/deeper", "Typst/slides"),
            "project_templates": ("Research/article", "Talk"),
            "tokens": ("author", "Venue"),
        })

    def test_cached_snapshot_avoids_repeated_scans_and_token_reads(self):
        catalog = CompletionCatalog()
        with patch("makeproject.completion_catalog.monotonic", return_value=10.0), \
             patch.object(library, "list_file_template_names", return_value=["a.py"]) as files, \
             patch("makeproject.completion_catalog._all_file_template_folders", return_value=["web"]) as folders, \
             patch.object(library, "list_project_templates", return_value=["project"]) as projects, \
             patch.object(library, "load_custom_tokens", return_value={"author": ""}) as tokens:
            first = catalog.snapshot()
            for _ in range(20):
                self.assertEqual(catalog.snapshot(), first)
            for reader in (files, folders, projects, tokens):
                reader.assert_called_once()

    def test_manual_refresh_bypasses_cache(self):
        catalog = CompletionCatalog()
        with patch("makeproject.completion_catalog.monotonic", return_value=10.0):
            self.assertEqual(catalog.snapshot()["file_templates"], ())
            library.save_file_template("new.py", "body")
            self.assertEqual(catalog.snapshot()["file_templates"], ())
            self.assertEqual(catalog.snapshot(force=True)["file_templates"], ("new.py",))

    def test_invalidating_refreshes_saved_changes_immediately(self):
        catalog = CompletionCatalog()
        with patch("makeproject.completion_catalog.monotonic", return_value=10.0):
            catalog.snapshot()
            library.save_custom_tokens({"email": "example.invalid"})
            catalog.invalidate()
            self.assertEqual(catalog.snapshot()["tokens"], ("email",))

    def test_expired_snapshot_observes_external_directory_changes(self):
        catalog = CompletionCatalog()
        with patch("makeproject.completion_catalog.monotonic", return_value=10.0):
            catalog.snapshot()
        (self.files / "external/empty").mkdir(parents=True)
        (self.files / "external/new.py").write_text("body")
        with patch("makeproject.completion_catalog.monotonic", return_value=11.01):
            data = catalog.snapshot()
        self.assertEqual(data["file_templates"], ("external/new.py",))
        self.assertEqual(data["folders"], ("external", "external/empty"))

    def test_callers_cannot_mutate_catalog_cache(self):
        library.save_file_template("a.py", "body")
        catalog = CompletionCatalog()
        data = catalog.snapshot()
        data["file_templates"] = ("injected.py",)
        self.assertEqual(catalog.snapshot()["file_templates"], ("a.py",))

    def test_snapshot_does_not_load_template_contents_or_execute_python_tokens(self):
        library.save_file_template("binary.png", b"\x00\xff")
        library.save_custom_tokens({"computed": {"type": "python", "value": "raise AssertionError('executed')"}})
        with patch.object(library, "get_file_template", side_effect=AssertionError("read file contents")), \
             patch.object(library, "load_project_template", side_effect=AssertionError("read project contents")), \
             patch("makeproject.template_engine._execute_python", side_effect=AssertionError("executed Python")):
            data = CompletionCatalog().snapshot()
        self.assertEqual(data["file_templates"], ("binary.png",))
        self.assertEqual(data["tokens"], ("computed",))

    def test_ignored_directories_and_symlinks_are_not_suggested(self):
        (self.files / ".git/objects").mkdir(parents=True)
        (self.files / "real/empty").mkdir(parents=True)
        (self.files / "shortcut").symlink_to(self.files / "real", target_is_directory=True)
        data = CompletionCatalog().snapshot()
        self.assertEqual(data["folders"], ("real", "real/empty"))

    def test_unavailable_source_does_not_break_other_suggestions(self):
        library.save_custom_tokens({"author": "Example"})
        with patch.object(library, "list_file_template_names", side_effect=PermissionError("unavailable")):
            data = CompletionCatalog().snapshot()
        self.assertEqual(data["file_templates"], ())
        self.assertEqual(data["tokens"], ("author",))
