import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch, MagicMock

from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject import library
from makeproject.preview import PreviewRequest, PreviewResult
from makeproject.template_engine import FileNode, TokenContext, YAMLParseError, build_file_tree, parse_yaml
from makeproject.ui.window import MakeProjectWindow, HistoryAction
from test_library import StorageTestCase
from test_preview import drain_until


APP = QApplication.instance() or QApplication([])


class WindowTests(StorageTestCase):
    def setUp(self):
        # processEvents alone does not deliver deferred deletions outside app.exec().
        # Destroy previous fixtures and their focus timers before activating a new window.
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()
        for target in ("cleanup_updates", "get_app_path"):
            patcher = patch(f"makeproject.ui.window.{target}", return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)
        warning = patch("makeproject.ui.window.QMessageBox.warning")
        self.warning = warning.start()
        self.addCleanup(warning.stop)
        self.window = MakeProjectWindow()
        self.window.show()
        self.window.activateWindow()
        APP.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window._force_quit = True
        self.window.close()
        self.window._preview_controller._thread.join(2)
        if self.window._generation_job is not None:
            self.window._generation_job._thread.join(2)
        self.window.deleteLater()
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_undo_in_details_field_never_runs_structural_history(self):
        structural = MagicMock()
        self.window._push_history_action(HistoryAction(structural, structural))
        field = self.window.details_panel.title_input
        field.setFocus()
        field.setText("")
        field.insert("Project name")
        APP.processEvents()
        self.window._undo()
        self.assertEqual(field.text(), "")
        structural.assert_not_called()
        self.window._redo()
        self.assertEqual(field.text(), "Project name")

    def test_hyphenated_keyword_error_keeps_source_line_and_suggests_correction(self):
        library.save_file_template("typst/proposal.typ", "Proposal content")
        source = "\n".join([
            "# ---", "# description: Proposal", "# ---", '- "{mp:title}":',
            "  - folder: preamble", "    contents:", "      # Existing file template",
            "      - file-template: typst/proposal.typ",
        ])
        data, error = parse_yaml(source)
        self.assertIsNone(error)
        with self.assertRaises(YAMLParseError) as caught:
            build_file_tree(data, TokenContext(title="Demo"))
        message, line = self.window._describe_yaml_error(caught.exception, source)
        self.assertEqual(line, 8)
        self.assertIn('Use "file_template"', message)
        self.assertIn("(line 8)", message)
        self.assertNotIn("shorthand folder", message)

    def test_yaml_undo_keeps_document_history_and_cursor(self):
        editor = self.window.yaml_editor
        editor.setPlainText("- a.txt")
        editor.setFocus()
        editor.moveCursor(editor.textCursor().MoveOperation.End)
        editor.insertPlainText("\n- b.txt")
        APP.processEvents()
        self.window._undo()
        self.assertEqual(editor.toPlainText(), "- a.txt")
        self.window._redo()
        self.assertEqual(editor.toPlainText(), "- a.txt\n- b.txt")
        self.assertEqual(self.window._history, [])

    def test_command_enter_reaches_editor_instead_of_generation(self):
        editor = self.window.yaml_editor
        editor.setPlainText("- a.txt")
        editor.setFocus()
        with patch("makeproject.ui.window.QFileDialog.getExistingDirectory") as chooser:
            QTest.keyClick(editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
            chooser.assert_not_called()
        self.assertEqual(editor.toPlainText(), "- a.txt\n")

    def test_command_f_opens_local_editor_search(self):
        editor = self.window.yaml_editor
        editor.setFocus()
        QTest.keyClick(editor, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(editor._find_bar.isVisible())
        self.assertTrue(editor._find_input.hasFocus())

    def test_completion_catalog_uses_real_library_and_current_metadata_fields(self):
        library.save_file_template("presentation.typ", "content")
        library.save_project_template("Research", "- output.txt")
        library.update_custom_token("author", "Ada")
        self.window.details_panel.set_custom_fields([{"token": "talk_date", "label": "Talk Date"}])
        data = self.window._completion_data(force=True)
        self.assertIn("presentation.typ", data["file_templates"])
        self.assertIn("Research", data["project_templates"])
        self.assertIn("author", data["tokens"])
        self.assertIn("talk_date", data["tokens"])
        self.assertIsNone(self.window.preview_panel.content_view._completion)

    def test_manual_suggestions_refresh_after_template_rename(self):
        library.save_file_template("before.typ", "content")
        editor = self.window.yaml_editor
        editor.setPlainText("- file_template: ")
        editor.moveCursor(editor.textCursor().MoveOperation.End)
        editor.setFocus()
        editor.show_completions()
        controller = editor._completion
        names = lambda: [controller.model.item(row).text() for row in range(controller.model.rowCount())]
        self.assertIn("before.typ", names())
        controller.hide()
        library.rename_file_template("before.typ", "after.typ")
        self.window.activateWindow()
        editor.setFocus()
        APP.processEvents()
        editor.show_completions()
        self.assertIn("after.typ", names())
        self.assertNotIn("before.typ", names())

    def test_new_project_preserves_previous_unsaved_draft(self):
        library.save_project_template("original", "- a.txt")
        self.window._load_project_template("original")
        self.window.yaml_editor.setPlainText("- changed.txt")
        self.window._new_project()
        self.assertEqual(self.window._project_template_drafts["original"], "- changed.txt")
        self.assertEqual(library.load_project_template("original"), "- a.txt")

    def test_stale_preview_result_is_discarded_during_debounce(self):
        result = PreviewResult(PreviewRequest(self.window._preview_revision, "", "", {}))
        self.window._schedule_preview_update()
        with patch.object(self.window.preview_panel, "update_tree") as update:
            self.window._apply_preview_result(result)
            update.assert_not_called()

    def test_clear_project_invalidates_pending_preview_and_cached_structure(self):
        tree = FileNode("", is_folder=True, children=[FileNode("old.txt")])
        self.window.preview_panel.update_tree(tree)
        request = PreviewRequest(self.window._preview_revision, "", "", {})
        self.window._clear_project_view()
        self.window._apply_preview_result(PreviewResult(request, tree=tree))
        self.assertEqual(self.window.preview_panel.tree.topLevelItemCount(), 0)
        self.window.preview_panel.update_tree(tree)
        self.assertEqual(self.window.preview_panel.tree.topLevelItemCount(), 1)

    def test_update_cancel_preserves_unsaved_edits_and_never_downloads(self):
        dialog = MagicMock()
        self.window._update_dialog = dialog
        with patch.object(self.window, "_has_any_unsaved_changes", return_value=True), \
             patch("makeproject.ui.window.UnsavedChangesDialog") as unsaved, \
             patch("makeproject.ui.window.UpdateDownloader") as downloader:
            unsaved.return_value.exec.return_value = 0
            self.window._download_update("https://example.invalid/update.zip")
            downloader.assert_not_called()
            dialog.mark_finished.assert_called_once()

    def test_preview_evaluates_python_while_event_loop_is_responsive(self):
        self.window.yaml_editor.setPlainText(
            '- file: result.txt\n  content: |\n'
            '    {mp.py}\n    import time\n    time.sleep(0.1)\n'
            '    result = "done"\n    {/mp.py}\n'
        )
        self.window._update_preview()
        self.assertTrue(drain_until(lambda: self.window._last_valid_tree is not None))
        tree = self.window._last_valid_tree
        self.assertEqual(tree.children[0].content.strip(), "done")

    def test_typst_file_template_preview_executes_spaced_python_on_line_14(self):
        source = "// Header\n" * 11 + "title: [{mp:title}],\nvenue: [Conference],\ndate: [{ mp.py: 2+3 }],\n"
        library.save_file_template("presentation.typ", source)
        self.window.yaml_editor.setPlainText('- file: talk.typ\n  template: presentation.typ\n')
        self.window._last_valid_tree = None
        self.window._update_preview()
        self.assertTrue(drain_until(lambda: self.window._last_valid_tree is not None))
        item = self.window.preview_panel.tree.topLevelItem(0)
        self.assertEqual(item.text(0), "talk.typ")
        self.window.preview_panel.tree.setCurrentItem(item)
        self.assertEqual(self.window.preview_panel.content_view.toPlainText().splitlines()[13],
                         "date: [5],")
        self.warning.assert_not_called()

    def test_folder_apply_to_all_does_not_answer_file_conflicts(self):
        def generate(tree, output, progress, conflict, **kwargs):
            self.assertEqual(conflict(output / "folder", output, True), "merge")
            self.assertEqual(conflict(output / "file", output, False), "keep")
            self.assertEqual(conflict(output / "folder2", output, True), "merge")
            return True, "done"

        with patch("makeproject.generation.generate_project", side_effect=generate), \
             patch.object(self.window, "_prompt_file_conflict", side_effect=["merge_all", "keep"]) as prompt, \
             patch("makeproject.ui.window.QDesktopServices.openUrl", return_value=True):
            self.window._generate_tree(FileNode("root", is_folder=True, children=[FileNode("test")]), self.base)
            self.assertTrue(drain_until(lambda: self.window._generation_job is None))
        self.assertEqual(prompt.call_count, 2)

    def test_standalone_binary_generation_preserves_content(self):
        destination = self.base / "image.png"
        with patch("makeproject.ui.window.QFileDialog.getSaveFileName", return_value=(str(destination), "")), \
             patch("makeproject.ui.window.QDesktopServices.openUrl", return_value=True):
            self.window._generate_file_from_template("old.png", b"\x89PNG\x00\xff")
            self.assertTrue(drain_until(lambda: self.window._generation_job is None))
        self.warning.assert_not_called()
        self.assertEqual(destination.read_bytes(), b"\x89PNG\x00\xff")

    def test_standalone_generation_uses_actual_chosen_filename(self):
        destination = self.base / "renamed.txt"
        with patch("makeproject.ui.window.QFileDialog.getSaveFileName", return_value=(str(destination), "")), \
             patch("makeproject.ui.window.QDesktopServices.openUrl", return_value=True):
            self.window._generate_file_from_template("old.txt", "{mp:filename}/{mp:file_stem}/{mp:file_ext}")
            self.assertTrue(drain_until(lambda: self.window._generation_job is None))
        self.assertEqual(destination.read_text(), "renamed.txt/renamed/.txt")
