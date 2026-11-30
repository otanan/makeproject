"""Exercise suggestion acceptance through actual editor key and mouse events."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
import unittest
from unittest.mock import Mock

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QInputMethodEvent, QKeyEvent, QTextCursor
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication

from makeproject.ui.editors import CodeEditor


APP = QApplication.instance() or QApplication([])


class PopupVisibilityEvents(QObject):
    def __init__(self, popup):
        super().__init__(popup)
        self.events = []
        popup.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Hide, QEvent.Type.Show):
            self.events.append(event.type())
        return False


class CompletionUITests(unittest.TestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.data = {
            "file_templates": ("main.py", "presentation.typ", "preamble/presentation.typ", "notes #1: draft.typ"),
            "folders": ("preamble", "web/assets"),
            "project_templates": ("Research Article", "Web App"),
            "tokens": ("author", "venue"),
        }
        self.provider = Mock(side_effect=lambda **kwargs: self.data.copy())
        self.editor = CodeEditor(indent_size=2, placeholder="")
        self.editor.set_completion_provider(self.provider, yaml_mode=True)
        self.editor.resize(750, 450)
        self.editor.show()
        self.editor.activateWindow()
        self.editor.setFocus()
        APP.processEvents()
        self.controller = self.editor._completion

    def tearDown(self):
        self.editor.close()
        self.editor.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def text(self, source, position=None):
        self.editor.setPlainText(source)
        cursor = self.editor.textCursor()
        position = len(source) if position is None else position
        cursor.setPosition(len(source[:position].encode("utf-16-le")) // 2)
        self.editor.setTextCursor(cursor)
        self.editor.activateWindow()
        self.editor.setFocus()
        APP.processEvents()

    def show(self):
        self.editor.show_completions()
        self.assertTrue(self.controller.popup.isVisible())

    def select(self, label):
        for row in range(self.controller.model.rowCount()):
            if self.controller.model.item(row).text() == label:
                self.controller.popup.setCurrentIndex(self.controller.completer.completionModel().index(row, 0))
                return
        self.fail(f"Missing suggestion {label!r}")

    def test_automatic_path_suggestions_and_enter_acceptance(self):
        self.text("- file_template: ")
        QTest.keyClicks(self.editor, "pre")
        QTest.qWait(150)
        self.assertTrue(self.controller.popup.isVisible())
        self.select("presentation.typ")
        QTest.keyClick(self.editor, Qt.Key.Key_Return)
        self.assertEqual(self.editor.toPlainText(), "- file_template: presentation.typ")

    def test_typing_preserves_visible_popup_and_selected_unchanged_suggestion(self):
        self.text("- file_template: pre")
        self.show()
        self.select("preamble/presentation.typ")
        watcher = PopupVisibilityEvents(self.controller.popup)
        resets = QSignalSpy(self.controller.model.modelReset)
        row = self.controller.model.item(1)
        QTest.keyClicks(self.editor, "s")
        self.assertTrue(self.controller.popup.isVisible())
        self.assertEqual(self.controller.popup.currentIndex().data(), "preamble/presentation.typ")
        self.assertIs(self.controller.model.item(1), row)
        self.assertEqual(watcher.events, [])
        self.assertEqual(len(resets), 0)
        QTest.qWait(160)
        self.assertEqual(watcher.events, [])
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), "- file_template: preamble/presentation.typ")

    def test_filtering_and_backspace_update_without_hiding(self):
        self.text("- file_template: ")
        self.show()
        self.select("presentation.typ")
        watcher = PopupVisibilityEvents(self.controller.popup)
        QTest.keyClicks(self.editor, "pre")
        self.assertTrue(self.controller.popup.isVisible())
        self.assertEqual(self.controller.model.rowCount(), 2)
        self.assertEqual(self.controller.popup.currentIndex().data(), "presentation.typ")
        for _ in range(3):
            QTest.keyClick(self.editor, Qt.Key.Key_Backspace)
        self.assertEqual(self.controller.model.rowCount(), 4)
        self.assertEqual(self.controller.popup.currentIndex().data(), "presentation.typ")
        self.assertEqual(watcher.events, [])

    def test_new_results_are_current_before_immediate_acceptance(self):
        self.text("- file_template: ")
        self.show()
        self.select("main.py")
        watcher = PopupVisibilityEvents(self.controller.popup)
        QTest.keyClicks(self.editor, "pres")
        # No timer wait: the selected row must correspond to the new prefix.
        chosen = self.controller.popup.currentIndex().data()
        self.assertIn(chosen, ("presentation.typ", "preamble/presentation.typ"))
        self.assertEqual(watcher.events, [])
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), "- file_template: " + chosen)

    def test_popup_typing_and_shift_do_not_reopen_the_window(self):
        self.text("- file_template: pre")
        self.show()
        watcher = PopupVisibilityEvents(self.controller.popup)
        QTest.keyClick(self.controller.popup, Qt.Key.Key_Shift)
        QApplication.sendEvent(self.controller.popup, QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_S, Qt.KeyboardModifier.ShiftModifier, "S",
        ))
        self.assertEqual(self.editor.toPlainText(), "- file_template: preS")
        self.assertTrue(self.controller.popup.isVisible())
        self.assertEqual(watcher.events, [])

    def test_input_method_commit_keeps_suggestions_visible(self):
        self.data["file_templates"] = ("résumé.typ", "résultat.typ")
        self.text("- file_template: r")
        self.show()
        watcher = PopupVisibilityEvents(self.controller.popup)
        event = QInputMethodEvent()
        event.setCommitString("é")
        QApplication.sendEvent(self.editor, event)
        self.assertEqual(self.editor.toPlainText(), "- file_template: ré")
        self.assertTrue(self.controller.popup.isVisible())
        self.assertEqual(self.controller.model.rowCount(), 2)
        self.assertEqual(watcher.events, [])

    def test_no_matches_hide_popup_and_escape_prevents_delayed_reopening(self):
        self.text("- file_template: pre")
        self.show()
        QTest.keyClicks(self.editor, "zzzz")
        self.assertFalse(self.controller.popup.isVisible())
        QTest.qWait(150)
        self.assertFalse(self.controller.popup.isVisible())
        self.text("- file_template: pre")
        self.show()
        QTest.keyClicks(self.editor, "s")
        QTest.keyClick(self.editor, Qt.Key.Key_Escape)
        QTest.qWait(150)
        self.assertFalse(self.controller.popup.isVisible())

    def test_keyword_completion_adds_colon_without_eating_next_line(self):
        source = "- fil\n- folder: src"
        self.text(source, len("- fil"))
        self.show()
        self.select("file_template")
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), "- file_template: \n- folder: src")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), source)
        self.provider.assert_not_called()

    def test_template_matching_output_filename_is_ranked_first(self):
        self.text("- file: presentation.typ\n  template: ")
        self.show()
        self.assertEqual(self.controller.model.item(0).text(), "presentation.typ")

    def test_quoted_midword_completion_preserves_comment_and_is_one_undo(self):
        source = '  template: "presWRONG.typ" # keep this'
        self.text(source, source.index("WRONG"))
        self.show()
        self.select("presentation.typ")
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), '  template: "presentation.typ" # keep this')
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), source)

    def test_unsafe_yaml_name_is_quoted(self):
        self.text("- file_template: not")
        self.show()
        QTest.keyClick(self.editor, Qt.Key.Key_Return)
        self.assertEqual(self.editor.toPlainText(), '- file_template: "notes #1: draft.typ"')

    def test_typing_after_completion_undoes_separately(self):
        source = "- file_template: pres"
        self.text(source)
        self.show()
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        QTest.keyClicks(self.editor, " # chosen")
        self.assertEqual(self.editor.toPlainText(), "- file_template: presentation.typ # chosen")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "- file_template: presentation.typ")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), source)
        self.editor.redo()
        self.editor.redo()
        self.assertEqual(self.editor.toPlainText(), "- file_template: presentation.typ # chosen")

    def test_token_completion_preserves_unicode_and_existing_close_brace(self):
        source = 'title: [😀 { mp:ti }],'
        self.editor.set_completion_provider(self.provider, yaml_mode=False)
        self.text(source, source.index("ti }") + 2)
        self.show()
        self.select("title")
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), 'title: [😀 { mp:title }],')

    def test_escape_preserves_text_then_enter_inserts_newline(self):
        self.text("- file_template: pre")
        self.show()
        QTest.keyClick(self.editor, Qt.Key.Key_Escape)
        self.assertFalse(self.controller.popup.isVisible())
        self.assertEqual(self.editor.toPlainText(), "- file_template: pre")
        QTest.keyClick(self.editor, Qt.Key.Key_Return)
        self.assertEqual(self.editor.toPlainText(), "- file_template: pre\n")

    def test_arrows_change_suggestion_without_moving_editor_cursor(self):
        self.text("- file_template: ")
        position = self.editor.textCursor().position()
        self.show()
        QTest.keyClick(self.editor, Qt.Key.Key_Down)
        self.assertEqual(self.controller.popup.currentIndex().row(), 1)
        self.assertEqual(self.editor.textCursor().position(), position)

    def test_macos_arrows_navigate_from_editor_and_popup(self):
        # Native macOS arrow events include KeypadModifier, even on laptops.
        for target_name in ("editor", "popup"):
            with self.subTest(target=target_name):
                source = "- file_template: "
                self.text(source)
                position = self.editor.textCursor().position()
                self.show()
                target = self.editor if target_name == "editor" else self.controller.popup
                count = self.controller.model.rowCount()
                for key, row in (
                    (Qt.Key.Key_Down, 1), (Qt.Key.Key_Up, 0),
                    (Qt.Key.Key_Up, count - 1), (Qt.Key.Key_Down, 0),
                    (Qt.Key.Key_Down, 1),
                ):
                    QTest.keyClick(target, key, Qt.KeyboardModifier.KeypadModifier)
                    self.assertTrue(self.controller.popup.isVisible())
                    self.assertEqual(self.controller.popup.currentIndex().row(), row)
                    self.assertEqual(self.editor.textCursor().position(), position)
                    self.assertEqual(self.editor.toPlainText(), source)
                chosen = self.controller.popup.currentIndex().data(Qt.ItemDataRole.UserRole).insert_text
                QTest.keyClick(target, Qt.Key.Key_Return)
                self.assertEqual(self.editor.toPlainText(), source + chosen)

    def test_keypad_page_navigation_and_enter_acceptance(self):
        self.data["file_templates"] = tuple(f"file{i:02d}.py" for i in range(20))
        self.text("- file_template: ")
        self.show()
        for key, row in ((Qt.Key.Key_PageDown, 7), (Qt.Key.Key_PageUp, 0), (Qt.Key.Key_Down, 1)):
            QTest.keyClick(self.controller.popup, key, Qt.KeyboardModifier.KeypadModifier)
            self.assertTrue(self.controller.popup.isVisible())
            self.assertEqual(self.controller.popup.currentIndex().row(), row)
        QTest.keyClick(self.controller.popup, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
        self.assertEqual(self.editor.toPlainText(), "- file_template: file01.py")

    def test_shift_arrow_keeps_text_selection_behavior(self):
        self.text("- file_template: pre\n- file: next.py", len("- file_template: pre"))
        self.show()
        QTest.keyClick(self.editor, Qt.Key.Key_Down,
                       Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.KeypadModifier)
        self.assertFalse(self.controller.popup.isVisible())
        self.assertTrue(self.editor.textCursor().hasSelection())

    def test_command_enter_keeps_line_insertion_behavior_with_popup_visible(self):
        self.text("- file_template: pre")
        self.show()
        QTest.keyClick(self.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.editor.toPlainText(), "- file_template: pre\n")
        self.assertFalse(self.controller.popup.isVisible())

    def test_mouse_accepts_a_completion(self):
        self.text("- file_template: pre")
        self.show()
        self.select("presentation.typ")
        rect = self.controller.popup.visualRect(self.controller.popup.currentIndex())
        QTest.mouseClick(self.controller.popup.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        self.assertEqual(self.editor.toPlainText(), "- file_template: presentation.typ")

    def test_read_only_and_changed_document_reject_stale_completion(self):
        self.text("- file_template: pre")
        self.show()
        index = self.controller.popup.currentIndex()
        self.editor.setReadOnly(True)
        self.controller._activate(index)
        self.assertEqual(self.editor.toPlainText(), "- file_template: pre")
        self.assertFalse(self.controller.popup.isVisible())
        self.editor.setReadOnly(False)
        self.text("- file_template: pre")
        self.show()
        index = self.controller.popup.currentIndex()
        self.editor.setPlainText("new document")
        self.controller._activate(index)
        self.assertEqual(self.editor.toPlainText(), "new document")

    def test_normal_file_typing_does_not_query_library(self):
        self.editor.set_completion_provider(self.provider, yaml_mode=False)
        self.text("Normal prose ")
        QTest.keyClicks(self.editor, "more text")
        QTest.qWait(150)
        self.provider.assert_not_called()
        self.assertFalse(self.controller.popup.isVisible())

    def test_document_switch_hides_suggestions_when_widget_signals_are_blocked(self):
        self.text("- file_template: pre")
        self.show()
        self.editor.blockSignals(True)
        try:
            self.editor.setPlainText("- folder: replacement")
        finally:
            self.editor.blockSignals(False)
        self.assertFalse(self.controller.popup.isVisible())

    def test_completion_avoids_whole_document_copy(self):
        self.text("// text\n" * 10000 + "{mp:ti")
        self.editor.set_completion_provider(self.provider, yaml_mode=False)
        self.editor.toPlainText = lambda: self.fail("Completion copied the entire document")
        self.show()
        self.select("title")
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.textCursor().block().text(), "{mp:title}")

    def test_long_literal_content_only_suggests_tokens(self):
        content = "- file: example.txt\n  content: |\n" + "    content\n" * 400
        self.text(content + "    file_t")
        self.editor.show_completions()
        self.assertFalse(self.controller.popup.isVisible())
        self.provider.assert_not_called()
        self.text(content + "    {mp:ti")
        self.show()
        self.select("title")
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertTrue(self.editor.toPlainText().endswith("    {mp:title}"))

    def test_physical_control_space_opens_suggestions(self):
        self.text("- ")
        modifier = Qt.KeyboardModifier.MetaModifier if sys.platform == "darwin" else Qt.KeyboardModifier.ControlModifier
        QTest.keyClick(self.editor, Qt.Key.Key_Space, modifier)
        self.assertTrue(self.controller.popup.isVisible())
        self.assertEqual(self.editor.toPlainText(), "- ")
