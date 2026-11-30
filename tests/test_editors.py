"""Behavioral regressions for the shared editor; run with QT_QPA_PLATFORM=offscreen."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject.highlighter import FileTemplateHighlighter, PythonHighlighter, YAMLHighlighter
from makeproject.ui.editors import CodeEditor


class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor = CodeEditor(indent_size=4, placeholder="Template content")
        self.editor.resize(700, 400)
        self.editor.show()
        self.editor.setFocus()
        self.app.processEvents()

    def tearDown(self):
        self.editor.close()
        self.editor.deleteLater()
        self.app.processEvents()

    def text(self, value, anchor=0, position=None):
        self.editor.setPlainText(value)
        cursor = self.editor.textCursor()
        cursor.setPosition(anchor)
        if position is not None:
            cursor.setPosition(position, QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)

    def key(self, key, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.keyClick(self.editor, key, modifiers)

    def test_tab_indents_selection_without_erasing_it(self):
        self.text("one\ntwo\nthree", 0, 8)
        self.key(Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), "    one\n    two\nthree")
        self.assertTrue(self.editor.textCursor().hasSelection())
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "one\ntwo\nthree")

    def test_reversed_selection_preserved_by_indent_and_outdent(self):
        self.text("one\ntwo\nthree", 7, 1)
        self.key(Qt.Key.Key_Tab)
        cursor = self.editor.textCursor()
        self.assertLess(cursor.position(), cursor.anchor())
        self.key(Qt.Key.Key_Backtab)
        self.assertEqual(self.editor.toPlainText(), "one\ntwo\nthree")
        self.assertEqual(self.editor.textCursor().position(), 1)

    def test_tab_uses_next_tab_stop(self):
        self.text("abc", 3)
        self.key(Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), "abc ")

    def test_backspace_uses_indentation_stop(self):
        self.text("      value", 6)
        self.key(Qt.Key.Key_Backspace)
        self.assertEqual(self.editor.toPlainText(), "    value")

    def test_enter_at_line_start_does_not_duplicate_indentation(self):
        self.text("    value", 0)
        self.key(Qt.Key.Key_Return)
        self.assertEqual(self.editor.toPlainText(), "\n    value")

    def test_enter_replacing_selection_is_one_undo(self):
        self.text("    first\n    second", 6, 16)
        self.key(Qt.Key.Key_Return)
        self.assertEqual(self.editor.toPlainText(), "    fi\n    cond")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "    first\n    second")

    def test_read_only_blocks_custom_editing_shortcuts(self):
        self.text("original", 3)
        self.editor.setReadOnly(True)
        for key, modifiers in (
            (Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier),
            (Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier),
            (Qt.Key.Key_Slash, Qt.KeyboardModifier.ControlModifier),
            (Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier),
            (Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier),
        ):
            self.key(key, modifiers)
        self.assertEqual(self.editor.toPlainText(), "original")

    def test_comment_mixed_selection_is_reversible(self):
        original = "# first\n# second\nthird"
        self.text(original, 0, len(original))
        self.key(Qt.Key.Key_Slash, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.editor.toPlainText(), "# # first\n# # second\n# third")
        self.key(Qt.Key.Key_Slash, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.editor.toPlainText(), original)

    def test_comment_syntax_follows_filename(self):
        self.editor.set_filename("script.ts")
        self.text("const x = 1", 4)
        self.key(Qt.Key.Key_Slash, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.editor.toPlainText(), "// const x = 1")
        self.editor.set_filename("report.tex")
        self.text("Hello", 2)
        self.key(Qt.Key.Key_Slash, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.editor.toPlainText(), "% Hello")

    def test_indent_with_unicode_preserves_selection(self):
        self.text("😀 hi\nworld", 2, 11)
        self.key(Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), "    😀 hi\n    world")
        self.key(Qt.Key.Key_Backtab)
        self.assertEqual(self.editor.textCursor().anchor(), 2)
        self.assertEqual(self.editor.textCursor().position(), 11)

    def test_move_line_and_undo_preserve_caret(self):
        self.text("first\n😀 second\nlast", 10)
        self.key(Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.editor.toPlainText(), "😀 second\nfirst\nlast")
        self.assertEqual(self.editor.textCursor().position(), 4)
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "first\n😀 second\nlast")

    def test_copy_last_line_down(self):
        self.text("first\nsecond", 9)
        self.key(Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.editor.toPlainText(), "first\nsecond\nsecond")
        self.assertEqual(self.editor.textCursor().position(), 16)

    def test_move_selection_down(self):
        self.text("a\nb\nc\nd", 0, 4)
        self.key(Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.editor.toPlainText(), "c\na\nb\nd")
        self.assertEqual(self.editor.textCursor().selectedText(), "a\u2029b")

    def test_delete_last_line(self):
        self.text("one\ntwo", 5)
        self.key(Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.editor.toPlainText(), "one")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "one\ntwo")

    def test_select_last_line(self):
        self.text("one\ntwo", 5)
        self.key(Qt.Key.Key_L, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.editor.textCursor().selectedText(), "two")

    def test_select_line_repeated_extends_selection(self):
        self.text("one\ntwo\nthree", 1)
        self.key(Qt.Key.Key_L, Qt.KeyboardModifier.ControlModifier)
        self.key(Qt.Key.Key_L, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.editor.textCursor().selectedText(), "one\u2029two\u2029")

    def test_command_enter_inserts_line_below_and_above(self):
        self.text("    value", 6)
        self.key(Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.editor.toPlainText(), "    value\n    ")
        self.key(Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.editor.toPlainText(), "    value\n    \n    ")
        self.assertEqual(self.editor.textCursor().blockNumber(), 1)

    def test_find_wraps_and_escape_restores_editor_focus(self):
        self.text("one two one")
        self.editor.show_find()
        self.editor._find_input.setText("one")
        self.assertEqual(self.editor.textCursor().selectionStart(), 0)
        QTest.keyClick(self.editor._find_input, Qt.Key.Key_Return)
        self.assertEqual(self.editor.textCursor().selectionStart(), 8)
        QTest.keyClick(self.editor._find_input, Qt.Key.Key_Return)
        self.assertEqual(self.editor.textCursor().selectionStart(), 0)
        QTest.keyClick(self.editor._find_input, Qt.Key.Key_Escape)
        self.assertFalse(self.editor._find_bar.isVisible())
        self.assertTrue(self.editor.hasFocus())

    def test_filename_switch_preserves_unsaved_text_and_undo(self):
        self.text("initial", 7)
        self.editor.insertPlainText(" edit")
        self.editor.set_filename("main.py")
        self.assertEqual(self.editor.toPlainText(), "initial edit")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "initial")

    def test_typing_does_not_copy_document_for_widget_bookkeeping(self):
        self.text("x\n" * 10000)
        self.editor.toPlainText = lambda: self.fail("Widget copied the entire document")
        self.key(Qt.Key.Key_A)
        self.editor.verticalScrollBar().setValue(50)
        self.app.processEvents()

    def formats(self, text, highlighter_cls=PythonHighlighter):
        self.editor.set_highlighter(highlighter_cls)
        self.editor.setPlainText(text)
        self.editor._highlighter.rehighlight()
        self.app.processEvents()
        return self.editor.document().firstBlock().layout().formats()

    def color_at(self, formats, position):
        for item in formats:
            if item.start <= position < item.start + item.length:
                return item.format.foreground().color().name()
        return None

    def test_python_hash_inside_string_is_not_comment(self):
        formats = self.formats('x = "# if 12" # comment')
        self.assertEqual(self.color_at(formats, 7), "#c3e88d")
        self.assertEqual(self.color_at(formats, 16), "#7f849c")

    def test_highlighting_offsets_after_emoji(self):
        formats = self.formats('"😀"; return 12')
        self.assertEqual(self.color_at(formats, 6), "#c792ea")
        self.assertEqual(self.color_at(formats, 13), "#f78c6c")

    def test_python_multiline_string_state(self):
        self.formats('x = """hello\n# inside\nend"""\nreturn 2')
        block = self.editor.document().findBlockByNumber(1)
        self.assertEqual(self.color_at(block.layout().formats(), 0), "#c3e88d")
        block = self.editor.document().findBlockByNumber(3)
        self.assertEqual(self.color_at(block.layout().formats(), 0), "#c792ea")

    def test_template_tokens_in_file_highlighter(self):
        self.editor.set_filename("report.tex")
        self.editor.setPlainText(r"\title{{mp:title}}")
        self.editor._highlighter.rehighlight()
        formats = self.editor.document().firstBlock().layout().formats()
        self.assertEqual(self.color_at(formats, 1), "#c792ea")
        self.assertEqual(self.color_at(formats, 8), "#1abc9d")

    def test_spaced_python_delimiters_in_typst_file_templates(self):
        self.editor.set_filename("presentation.typ")
        for token in (
            "{ mp.py: 2+3 }",
            "{\tMP.PY : 2+3\t}",
            "{ mp.py }",
            "{ /Mp.Py }",
        ):
            with self.subTest(token=token):
                text = f"date: [{token}],"
                self.editor.setPlainText(text)
                self.editor._highlighter.rehighlight()
                formats = self.editor.document().firstBlock().layout().formats()
                self.assertEqual(self.color_at(formats, text.index("{")), "#1abc9d")
                self.assertEqual(self.color_at(formats, text.lower().index("mp.py")), "#1abc9d")

    def test_spaced_text_tokens_in_file_template(self):
        self.editor.set_filename("presentation.typ")
        for token in ("{ mp:title }", "{\tMP : title\t}"):
            with self.subTest(token=token):
                text = f"title: [{token}],"
                self.editor.setPlainText(text)
                self.editor._highlighter.rehighlight()
                formats = self.editor.document().firstBlock().layout().formats()
                self.assertEqual(self.color_at(formats, text.index("title", 8)), "#1abc9d")

    def test_yaml_spaced_tokens_in_names_and_content(self):
        for text in (
            '- file: "{ mp:title }.typ"',
            '- folder: "{\tMP : title }"',
            '- "{ mp:title }":',
            'content: "{ mp:title }"',
        ):
            with self.subTest(text=text):
                formats = self.formats(text, YAMLHighlighter)
                self.assertEqual(self.color_at(formats, text.index("{")), "#1abc9d")
                self.assertEqual(self.color_at(formats, text.index("title")), "#1abc9d")

    def test_yaml_spaced_inline_python(self):
        for token in ("{ mp.py: 2+3 }", "{\tMP.PY : 2+3\t}"):
            with self.subTest(token=token):
                text = f'date: "{token}"'
                formats = self.formats(text, YAMLHighlighter)
                self.assertEqual(self.color_at(formats, text.index("{")), "#1abc9d")
                self.assertEqual(self.color_at(formats, text.index("2")), "#f78c6c")

    def test_yaml_python_blocks_with_spaced_delimiters(self):
        self.formats("content: |\n  { \tMp.Py }\n  result = 2+3\n  { \t/mP.pY }\n  result = 7", YAMLHighlighter)
        document = self.editor.document()
        for index in (1, 2):
            self.assertEqual(document.findBlockByNumber(index).userState(), YAMLHighlighter.PYTHON_BLOCK_STATE)
        closing = document.findBlockByNumber(3)
        self.assertEqual(closing.userState(), 0)
        self.assertEqual(self.color_at(closing.layout().formats(), 2), "#1abc9d")
        self.assertEqual(document.findBlockByNumber(4).userState(), 0)

    def test_yaml_highlight_after_unicode(self):
        formats = self.formats('- file: "😀 {mp:title}"', YAMLHighlighter)
        self.assertEqual(self.color_at(formats, 12), "#1abc9d")

    def test_preamble_enter_obeys_read_only_and_command_enter(self):
        editor = CodeEditor(indent_size=2, placeholder="", preamble_newlines=True)
        try:
            editor.setPlainText("# ---\n# title: test\n# ---\n- x")
            cursor = editor.textCursor()
            cursor.setPosition(12)
            editor.setTextCursor(cursor)
            editor.setReadOnly(True)
            QTest.keyClick(editor, Qt.Key.Key_Return)
            self.assertEqual(editor.document().blockCount(), 4)
            editor.setReadOnly(False)
            QTest.keyClick(editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(editor.document().findBlockByNumber(2).text(), "")
        finally:
            editor.deleteLater()


if __name__ == "__main__":
    unittest.main()
