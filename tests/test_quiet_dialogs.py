"""Quiet dialog controls preserve their existing choices and keyboard behavior."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QDialog, QSizeGrip

from makeproject.styles import load_qss
from makeproject.ui.delete_confirmation_dialog import DeleteConfirmationDialog, DeleteFolderConfirmationDialog
from makeproject.ui.empty_title_dialog import EmptyTitleDialog
from makeproject.ui.file_conflict_dialog import FileConflictDialog
from makeproject.ui.name_conflict_dialog import NameConflictDialog
from makeproject.ui.template_paths_dialog import TemplatePathsDialog
from makeproject.ui.unsaved_changes_dialog import UnsavedChangesDialog
from makeproject.ui.update_dialog import UpdateDialog
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class QuietDialogTests(StorageTestCase):
    def setUp(self):
        super().setUp()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.previous_style = APP.styleSheet()
        APP.setStyleSheet(load_qss("dark", 12))
        self.addCleanup(APP.setStyleSheet, self.previous_style)

    def show_dialog(self, dialog):
        dialog.show()
        dialog.activateWindow()
        APP.processEvents()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def settings(self, dark_mode=True):
        return TemplatePathsDialog(
            project_path=self.projects, file_path=self.files,
            custom_tokens_path=self.base / "tokens.yaml", project_generation_path=self.base / "output",
            default_project_path=self.projects, default_file_path=self.files,
            default_custom_tokens_path=self.base / "tokens.yaml", default_project_generation_path=self.base / "output",
            python_interpreter_path=Path("/usr/bin/python3"), default_python_interpreter_path=Path("/usr/bin/python3"),
            python_preamble="helper = 42", ui_font_size=12, editor_font_size=12, dark_mode=dark_mode,
        )

    def test_existing_default_choices_remain_safe_without_return_suffix(self):
        cases = [
            (lambda: DeleteConfirmationDialog("example.typ"), "cancel_button", "cancel", QDialog.DialogCode.Rejected),
            (lambda: DeleteFolderConfirmationDialog("examples", 3), "cancel_button", "cancel", QDialog.DialogCode.Rejected),
            (UnsavedChangesDialog, "cancel_button", "cancel", QDialog.DialogCode.Rejected),
            (lambda: NameConflictDialog("example.typ"), "keep_button", "keep", QDialog.DialogCode.Accepted),
            (lambda: FileConflictDialog("example.typ"), "keep_button", "keep", QDialog.DialogCode.Accepted),
            (lambda: FileConflictDialog("examples", True), "merge_button", "merge", QDialog.DialogCode.Accepted),
            (EmptyTitleDialog, "continue_button", "continue", QDialog.DialogCode.Accepted),
        ]
        for factory, default_name, choice, result in cases:
            with self.subTest(dialog=factory):
                dialog = self.show_dialog(factory())
                button = getattr(dialog, default_name)
                self.assertNotIn("↩", button.text())
                self.assertTrue(button.isDefault())
                QTest.keyClick(dialog, Qt.Key.Key_Return)
                self.assertEqual(dialog.choice, choice)
                self.assertEqual(dialog.result(), result)
                self.assertFalse(dialog.isVisible())

    def test_settings_appearance_live_signal_and_modified_state(self):
        dialog = self.show_dialog(self.settings())
        spy = QSignalSpy(dialog.dark_mode_changed)
        self.assertTrue(dialog.dark_mode())
        self.assertFalse(dialog.dark_mode_was_changed())
        dialog._appearance_combo.setCurrentIndex(dialog._appearance_combo.findData("light"))
        self.assertEqual(list(spy), [[False]])
        self.assertFalse(dialog.dark_mode())
        self.assertTrue(dialog.dark_mode_was_changed())
        self.assertFalse(dialog._python_preamble_editor._dark_mode)
        dialog._appearance_combo.setCurrentIndex(dialog._appearance_combo.findData("dark"))
        self.assertFalse(dialog.dark_mode_was_changed())
        self.assertEqual(list(spy), [[False], [True]])

    def test_settings_pages_resize_and_preserve_values(self):
        dialog = self.show_dialog(self.settings(False))
        self.assertIsNotNone(dialog.findChild(QSizeGrip))
        for index in range(dialog._stacked.count()):
            dialog._stacked.setCurrentIndex(index)
            dialog.resize(900, 640)
            APP.processEvents()
            self.assertEqual(dialog.width(), 900)
            self.assertEqual(dialog.height(), 640)
            page = dialog._stacked.currentWidget()
            self.assertGreater(page.width(), 800)
        self.assertEqual(dialog.project_path_text(), str(self.projects))
        self.assertEqual(dialog.python_preamble_text(), "helper = 42")
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

    def test_update_cancel_stays_blocked_while_downloading(self):
        dialog = self.show_dialog(UpdateDialog("3.0.0"))
        spy = QSignalSpy(dialog.update_requested)
        dialog.update_button.click()
        self.assertEqual(len(spy), 1)
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertTrue(dialog.isVisible())
        dialog.mark_finished(False, "Connection unavailable")
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertFalse(dialog.isVisible())

    def test_settings_tabs_do_not_replace_done_as_return_action(self):
        dialog = self.show_dialog(self.settings())
        dialog._tabs.buttons[1].click()
        APP.processEvents()
        QTest.keyClick(dialog, Qt.Key.Key_Return)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertFalse(dialog.isVisible())
