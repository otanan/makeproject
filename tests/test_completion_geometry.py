"""Completion windows never cover the line being edited, including screen edges."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest

from PyQt6.QtCore import QEvent, QRect, QSize, Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject.ui.completion_popup import POPUP_LINE_GAP, _popup_geometry
from makeproject.ui.editors import CodeEditor

APP = QApplication.instance() or QApplication([])


class CompletionGeometryTests(unittest.TestCase):
    def test_prefers_below_when_the_full_popup_fits(self):
        line = QRect(200, 250, 1, 25)
        popup = _popup_geometry(line, QSize(400, 220), QRect(0, 0, 1000, 800))
        self.assertEqual(popup.top(), line.bottom() + 1 + POPUP_LINE_GAP)
        self.assertEqual(popup.left(), line.left())
        self.assertEqual(popup.size(), QSize(400, 220))
        self.assertFalse(popup.intersects(line))

    def test_uses_above_only_when_there_is_not_enough_space_below(self):
        line = QRect(200, 750, 1, 25)
        popup = _popup_geometry(line, QSize(400, 220), QRect(0, 0, 1000, 800))
        self.assertEqual(popup.bottom() + 1 + POPUP_LINE_GAP, line.top())
        self.assertEqual(popup.height(), 220)
        self.assertFalse(popup.intersects(line))

    def test_reduces_height_to_available_space_instead_of_covering_line(self):
        available = QRect(0, 0, 1000, 200)
        line = QRect(100, 80, 1, 24)
        popup = _popup_geometry(line, QSize(400, 300), available)
        self.assertEqual(popup.top(), line.bottom() + 1 + POPUP_LINE_GAP)
        self.assertEqual(popup.bottom(), available.bottom())
        self.assertTrue(available.contains(popup))
        self.assertFalse(popup.intersects(line))

    def test_clamps_width_and_right_edge_on_negative_coordinate_screen(self):
        available = QRect(-800, -100, 800, 600)
        line = QRect(-5, 50, 1, 25)
        popup = _popup_geometry(line, QSize(1000, 200), available)
        self.assertEqual(popup.width(), available.width())
        self.assertEqual(popup.left(), available.left())
        self.assertTrue(available.contains(popup))
        self.assertFalse(popup.intersects(line))

    def test_no_space_returns_empty_geometry(self):
        line = QRect(0, 0, 1, 40)
        self.assertTrue(_popup_geometry(line, QSize(400, 200), QRect(0, 0, 100, 40)).isEmpty())

    def editor(self):
        editor = CodeEditor(indent_size=2, placeholder='')
        editor.setStyleSheet('QPlainTextEdit { padding: 12px; border: 2px solid gray; }')
        editor.set_completion_provider(lambda **kwargs: {'file_templates': ('typst/proposal.typ', 'typst/presentation.typ')}, yaml_mode=True)
        editor.resize(700, 400)
        editor.move(30, 30)
        editor.show()
        editor.activateWindow()
        editor.setFocus()
        APP.processEvents()
        def cleanup():
            editor.close()
            editor.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(cleanup)
        return editor

    def set_cursor(self, editor, text):
        editor.setPlainText(text)
        cursor = editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        editor.setTextCursor(cursor)
        editor.setFocus()
        APP.processEvents()

    def test_popup_accounts_for_editor_gutter_and_padding(self):
        editor = self.editor()
        self.set_cursor(editor, '# Keep the typed line visible\n- file_template: typst/')
        controller = editor._completion
        editor.show_completions()
        APP.processEvents()
        self.assertTrue(controller.popup.isVisible())
        local_line = controller._visual_line_rect()
        line = QRect(editor.viewport().mapToGlobal(local_line.topLeft()), local_line.size())
        popup = controller.popup.frameGeometry()
        self.assertGreaterEqual(popup.top(), line.bottom() + 1 + POPUP_LINE_GAP)
        screen = editor.screen().availableGeometry()
        self.assertEqual(popup.left(), min(line.left(), screen.right() + 1 - popup.width()))
        self.assertFalse(popup.intersects(line))
        position = editor.textCursor().position()
        QTest.keyClick(editor, Qt.Key.Key_Down, Qt.KeyboardModifier.KeypadModifier)
        self.assertEqual(controller.popup.currentIndex().row(), 1)
        self.assertEqual(editor.textCursor().position(), position)

    def test_visual_line_anchor_tracks_wrapped_and_scrolled_text(self):
        editor = self.editor()
        editor.setLineWrapMode(editor.LineWrapMode.WidgetWidth)
        self.set_cursor(editor, ('# preceding text\n' * 45) + '  ' + ('description ' * 30) + '{mp:ti')
        rect = editor._completion._visual_line_rect()
        self.assertTrue(rect.contains(editor.cursorRect()))
        self.assertGreater(rect.height(), 0)
        self.assertLessEqual(rect.height(), editor.fontMetrics().height() * 2)
        self.assertTrue(editor.viewport().rect().intersects(rect))
