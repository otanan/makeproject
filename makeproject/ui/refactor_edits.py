"""Apply reference edits without replacing the editor document or losing its caret."""

from difflib import SequenceMatcher

from PyQt6.QtGui import QTextCursor


def replace_preserving_editor_state(editor, text):
    original = editor.toPlainText()
    if original == text:
        return
    edits = []
    for tag, old_start, old_end, new_start, new_end in SequenceMatcher(None, original, text, autojunk=False).get_opcodes():
        if tag != "equal":
            start = len(original[:old_start].encode("utf-16-le")) // 2
            end = len(original[:old_end].encode("utf-16-le")) // 2
            replacement = text[new_start:new_end]
            edits.append((start, end, replacement))

    def mapped_position(position):
        shift = 0
        for start, end, replacement in edits:
            length = len(replacement.encode("utf-16-le")) // 2
            if position < start:
                break
            if position <= end:
                return start + shift + min(position - start, length)
            shift += length - (end - start)
        return position + shift

    selection = editor.textCursor()
    position, anchor = mapped_position(selection.position()), mapped_position(selection.anchor())
    vertical = editor.verticalScrollBar().value()
    horizontal = editor.horizontalScrollBar().value()
    cursor = QTextCursor(editor.document())
    cursor.beginEditBlock()
    for start, end, replacement in reversed(edits):
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(replacement)
    cursor.endEditBlock()
    selection.setPosition(anchor)
    selection.setPosition(position, QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(selection)
    editor.verticalScrollBar().setValue(vertical)
    editor.horizontalScrollBar().setValue(horizontal)
