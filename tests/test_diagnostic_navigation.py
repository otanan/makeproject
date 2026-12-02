"""Diagnostic links open the editable source without discarding active drafts."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import re
from unittest.mock import patch

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication

from makeproject import library
from makeproject.diagnostics import SourceLocation
from makeproject.preview import PreviewBuilder, PreviewRequest
from makeproject.ui.panels import ROLE_ITEM_PATH
from makeproject.ui.window import MakeProjectWindow
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class DiagnosticNavigationTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()
        for name in ("cleanup_updates", "get_app_path"):
            patcher = patch(f"makeproject.ui.window.{name}", return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = MakeProjectWindow()
        self.window.show()
        self.window.activateWindow()
        APP.setActiveWindow(self.window)
        APP.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window._force_quit = True
        self.window.close()
        self.window._preview_controller._thread.join(2)
        self.window.deleteLater()
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def preview(self, source):
        self.window.yaml_editor.setPlainText(source)
        self.window._preview_timer.stop()
        self.window._preview_revision += 1
        request = PreviewRequest(self.window._preview_revision, source, "Demo", {})
        result = PreviewBuilder()(request)
        self.window._apply_preview_result(result)
        return result

    def activate_status(self):
        label = self.window.preview_panel.status_label
        match = re.search(r'href="([^"]+)"', label.text())
        self.assertIsNotNone(match, label.text())
        label.linkActivated.emit(match.group(1))
        APP.processEvents()

    def test_file_python_error_reveals_nested_template_and_focuses_reported_line(self):
        source = "// comment\n" * 40 + "{mp.py: {}['Template Base']}"
        library.save_file_template("preamble/base.cls", source)
        panel = self.window.file_templates_panel
        panel._folder_expanded["preamble"] = False
        panel.search_box.setText("does-not-match")
        panel.refresh_list(immediate=True)
        self.window.bottom_tabs._on_button_clicked(1)
        result = self.preview('- file_template: preamble/base.cls')
        self.assertIsNotNone(result.error)
        self.activate_status()
        self.assertEqual(panel._current_template, "preamble/base.cls")
        self.assertEqual(panel.editor.toPlainText(), source)
        self.assertEqual(panel.editor.textCursor().blockNumber(), 40)
        self.assertTrue(panel.editor.hasFocus())
        self.assertIs(self.window.bottom_stack.currentWidget(), panel)
        self.assertEqual(panel.search_box.text(), "")
        self.assertTrue(panel._folder_expanded["preamble"])
        self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), "preamble/base.cls")
        self.assertGreaterEqual(panel.editor.cursorRect().top(), 0)
        self.assertLess(panel.editor.cursorRect().bottom(), panel.editor.viewport().height())

    def test_same_file_link_keeps_unsaved_text_and_undo_history(self):
        library.save_file_template("broken.txt", "{mp.py: 1/0}")
        panel = self.window.file_templates_panel
        panel._load_template("broken.txt")
        panel.editor.moveCursor(panel.editor.textCursor().MoveOperation.End)
        panel.editor.insertPlainText("\nunsaved repair")
        self.preview('- file_template: broken.txt')
        self.activate_status()
        self.assertEqual(panel.editor.toPlainText(), "{mp.py: 1/0}\nunsaved repair")
        self.assertTrue(panel.editor.document().isUndoAvailable())
        panel.editor.undo()
        self.assertEqual(panel.editor.toPlainText(), "{mp.py: 1/0}")

    def test_switching_file_source_preserves_previous_and_destination_drafts(self):
        library.save_file_template("other.txt", "saved")
        library.save_file_template("broken.txt", "{mp.py: 1/0}")
        panel = self.window.file_templates_panel
        panel._load_template("other.txt")
        panel.editor.insertPlainText("unsaved ")
        panel._drafts["broken.txt"] = "repair draft"
        self.preview('- file_template: broken.txt')
        self.activate_status()
        self.assertEqual(panel.editor.toPlainText(), "repair draft")
        self.assertEqual(panel._drafts["other.txt"], "unsaved saved")
        self.assertEqual(library.get_file_template("other.txt"), "saved")

    def test_nested_project_error_opens_project_yaml_and_keeps_root_draft(self):
        library.save_project_template("Root", "- notes.txt")
        library.save_project_template("nested/Broken", "# Header\n- folder: [unclosed")
        self.window._load_project_template("Root")
        source = "# Unsaved root\n- project_template: nested/Broken"
        self.preview(source)
        self.activate_status()
        self.assertEqual(self.window.project_templates_panel.get_current_template_name(), "nested/Broken")
        self.assertEqual(self.window.yaml_editor.textCursor().blockNumber(), 1)
        self.assertTrue(self.window.yaml_editor.hasFocus())
        self.assertEqual(self.window._project_template_drafts["Root"], source)

    def test_yaml_runtime_and_missing_reference_links_focus_the_yaml_source(self):
        for source in ("# Header\n\n- file: '{mp.py: 1/0}'", "# Header\n\n- file_template: missing.txt"):
            with self.subTest(source=source):
                self.preview(source)
                self.activate_status()
                self.assertTrue(self.window.yaml_editor.hasFocus())
                self.assertEqual(self.window.yaml_editor.textCursor().blockNumber(), 2)

    def test_deleted_source_keeps_current_buffer_and_reports_unavailable(self):
        library.save_file_template("other.txt", "current")
        library.save_file_template("broken.txt", "{mp.py: 1/0}")
        panel = self.window.file_templates_panel
        panel._load_template("other.txt")
        self.preview('- file_template: broken.txt')
        (self.files / "broken.txt").unlink()
        self.activate_status()
        self.assertEqual(panel._current_template, "other.txt")
        self.assertEqual(panel.editor.toPlainText(), "current")
        self.assertIn("Cannot open source", self.window.status_label.text())

    def test_unnamed_file_draft_is_never_discarded_by_navigation(self):
        library.save_file_template("broken.txt", "{mp.py: 1/0}")
        panel = self.window.file_templates_panel
        panel._create_new_template()
        panel.editor.setPlainText("new unsaved content")
        self.window._open_diagnostic_source(SourceLocation("file_template", "broken.txt", 1))
        self.assertIsNone(panel._current_template)
        self.assertEqual(panel.editor.toPlainText(), "new unsaved content")
        self.assertIn("Name or save", self.window.status_label.text())

    def test_success_clears_previous_error_target(self):
        self.preview("- file: '{mp.py: 1/0}'")
        self.assertIn('href=', self.window.preview_panel.status_label.text())
        self.preview("- notes.txt")
        self.assertNotIn('href=', self.window.preview_panel.status_label.text())

    def test_unnamed_project_draft_is_never_discarded_by_navigation(self):
        library.save_project_template("Broken", "- file: [")
        self.window.project_templates_panel.clear_current_template()
        self.window.yaml_editor.setPlainText("# Unsaved project\n- project_template: Broken")
        original = self.window.yaml_editor.toPlainText()
        self.window._open_diagnostic_source(SourceLocation("project_template", "Broken", 1))
        self.assertFalse(self.window.project_templates_panel.get_current_template_name())
        self.assertEqual(self.window.yaml_editor.toPlainText(), original)
        self.assertIn("Name or save", self.window.status_label.text())

    def test_stale_preview_cannot_replace_current_error_destination(self):
        self.preview("# Header\n- file_template: missing.txt")
        current_text = self.window.preview_panel.status_label.text()
        stale = PreviewBuilder()(PreviewRequest(0, "- file: '{mp.py: 1/0}'", "Demo", {}))
        self.window._apply_preview_result(stale)
        self.assertEqual(self.window.preview_panel.status_label.text(), current_text)
        self.activate_status()
        self.assertEqual(self.window.yaml_editor.textCursor().blockNumber(), 1)
