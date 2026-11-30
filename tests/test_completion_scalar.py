"""Long YAML literals must not enable YAML keyword completion inside content."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QApplication, QPlainTextEdit

from makeproject.completion import get_completions, scalar_state_after_line
from makeproject.ui.completion_context import YamlScalarContext


APP = QApplication.instance() or QApplication([])


class ScalarContextTests(unittest.TestCase):
    def setUp(self):
        self.editor = QPlainTextEdit()
        self.document = self.editor.document()
        self.context = YamlScalarContext(self.document, self.editor)
        self.addCleanup(self.editor.deleteLater)

    def load_long_scalar(self, final="    file_t", count=400):
        self.editor.setPlainText("- file: output.txt\n  content: |\n" + "    literal text\n" * count + final)
        return self.document.lastBlock()

    def replace_block(self, number, text):
        cursor = QTextCursor(self.document.findBlockByNumber(number))
        cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
        # BlockUnderCursor includes the preceding separator except for block 0.
        cursor.setPosition(cursor.block().position())
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(text)

    def test_literal_opener_more_than_256_lines_away_is_recognized(self):
        block = self.load_long_scalar()
        self.assertGreater(block.blockNumber(), 256)
        self.assertTrue(self.context.is_in_scalar(block))

    def test_python_opener_more_than_256_lines_away_is_recognized(self):
        self.editor.setPlainText("- python: |\n" + "    value = 1\n" * 400 + "    template:")
        self.assertTrue(self.context.is_in_scalar(self.document.lastBlock()))

    def test_removing_opener_invalidates_cached_suffix(self):
        self.assertTrue(self.context.is_in_scalar(self.load_long_scalar()))
        self.replace_block(1, "  content: ordinary text")
        self.assertFalse(self.context.is_in_scalar(self.document.lastBlock()))
        self.replace_block(1, "  content: |")
        self.assertTrue(self.context.is_in_scalar(self.document.lastBlock()))

    def test_editing_opener_indentation_changes_body_boundary(self):
        self.assertTrue(self.context.is_in_scalar(self.load_long_scalar()))
        self.replace_block(1, "    content: |")
        self.assertFalse(self.context.is_in_scalar(self.document.lastBlock()))

    def test_dedenting_current_line_ends_scalar(self):
        block = self.load_long_scalar()
        self.assertTrue(self.context.is_in_scalar(block))
        self.replace_block(block.blockNumber(), "  template:")
        self.assertFalse(self.context.is_in_scalar(self.document.lastBlock()))

    def test_inserted_and_removed_newlines_invalidate_block_indices(self):
        self.assertTrue(self.context.is_in_scalar(self.load_long_scalar()))
        cursor = QTextCursor(self.document.findBlockByNumber(1))
        cursor.insertText("# comment\n# another\n")
        self.assertTrue(self.context.is_in_scalar(self.document.lastBlock()))
        cursor = QTextCursor(self.document.findBlockByNumber(1))
        cursor.setPosition(self.document.findBlockByNumber(4).position(), QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self.assertFalse(self.context.is_in_scalar(self.document.lastBlock()))

    def test_document_reload_drops_old_state(self):
        self.assertTrue(self.context.is_in_scalar(self.load_long_scalar()))
        self.editor.setPlainText("- file: plain.txt\n  template:")
        self.assertFalse(self.context.is_in_scalar(self.document.lastBlock()))

    def test_editing_current_block_reuses_preceding_state(self):
        block = self.load_long_scalar(count=1000)
        self.assertTrue(self.context.is_in_scalar(block))
        with patch("makeproject.ui.completion_context.scalar_state_after_line", wraps=scalar_state_after_line) as advance:
            self.replace_block(block.blockNumber(), "    file_template")
            self.assertTrue(self.context.is_in_scalar(self.document.lastBlock()))
            advance.assert_not_called()

    def test_editing_middle_recomputes_only_changed_suffix(self):
        block = self.load_long_scalar()
        self.assertTrue(self.context.is_in_scalar(block))
        with patch("makeproject.ui.completion_context.scalar_state_after_line", wraps=scalar_state_after_line) as advance:
            self.replace_block(350, "    changed content")
            self.assertTrue(self.context.is_in_scalar(self.document.lastBlock()))
            self.assertEqual(advance.call_count, block.blockNumber() - 350)

    def test_tokens_remain_available_inside_long_scalar(self):
        block = self.load_long_scalar(final="    {mp:ti")
        inside_scalar = self.context.is_in_scalar(block)
        self.assertTrue(inside_scalar)
        result = get_completions(block.text(), len(block.text()), yaml_mode=not inside_scalar)
        self.assertEqual([item.label for item in result.items], ["title"])

    def test_folded_and_chomping_headers(self):
        for marker in (">", ">-", "|+", "|2", ">2-"):
            with self.subTest(marker=marker):
                self.editor.setPlainText(f"- file: demo\n  content: {marker}\n    template:")
                self.assertTrue(self.context.is_in_scalar(self.document.lastBlock()))

    def test_invalid_block_is_not_scalar(self):
        self.assertFalse(self.context.is_in_scalar(self.document.lastBlock().next()))


if __name__ == "__main__":
    unittest.main()
