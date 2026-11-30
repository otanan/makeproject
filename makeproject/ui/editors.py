"""
Editor widgets with shared configuration for the app.
"""

import re
from typing import Optional, Type

from PyQt6.QtCore import Qt, QEvent

from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QToolButton

from ..highlighter import FileTemplateHighlighter
from ..styles import get_code_font
from ..widgets import IndentTextEdit


_METADATA_MARKER = re.compile(r'^\s*#\s*---\s*$')


class CodeEditor(IndentTextEdit):
    """
    Indented text editor configured with a code font and optional highlighter.
    """

    def __init__(
        self,
        *,
        indent_size: int,
        placeholder: str,
        highlighter_cls: Optional[Type] = None,
        dark_mode: bool = True,
        preamble_newlines: bool = False,
        parent=None,
    ):
        super().__init__(parent, indent_size=indent_size)
        self._preamble_newlines = preamble_newlines
        self._dark_mode = dark_mode
        self._find_bar = None
        self._filename = ""
        self._completion = None
        self.setFont(get_code_font())
        self.setPlaceholderText(placeholder)
        self._highlighter = None
        if highlighter_cls:
            self._highlighter = highlighter_cls(self.document(), dark_mode=dark_mode)
        self.set_dark_mode(dark_mode)

    def set_dark_mode(self, dark_mode):
        self._dark_mode = dark_mode
        super().set_dark_mode(dark_mode)
        if self._highlighter:
            self._highlighter.set_dark_mode(dark_mode)
        self._update_find_style()
        if self._completion:
            self._completion.set_dark_mode(dark_mode)

    def set_completion_provider(self, provider, *, yaml_mode=False):
        from .completion_popup import EditorCompletion
        if self._completion is None:
            self._completion = EditorCompletion(self, provider, yaml_mode=yaml_mode)
        else:
            self._completion.hide()
            self._completion.provider = provider
            self._completion.yaml_mode = yaml_mode

    def show_completions(self):
        if self._completion is not None:
            self._completion.show(manual=True)

    def set_highlighter(self, highlighter_cls: Optional[Type]):
        if self._highlighter:
            self._highlighter.setDocument(None)
            self._highlighter = None
        if highlighter_cls:
            self._highlighter = highlighter_cls(self.document(), dark_mode=self._dark_mode)

    def set_filename(self, filename: str):
        """Select syntax and line-comment syntax without altering the document/undo stack."""
        self._filename = filename or ""
        if self._completion is not None:
            self._completion.hide()
        language = FileTemplateHighlighter.language_for_filename(self._filename)
        self._comment_prefix = FileTemplateHighlighter.COMMENT_PREFIXES.get(language)
        if isinstance(self._highlighter, FileTemplateHighlighter) and self._highlighter.language == language:
            return
        if self._highlighter:
            self._highlighter.setDocument(None)
        self._highlighter = FileTemplateHighlighter(
            self.document(), dark_mode=self._dark_mode, filename=self._filename
        )

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride:
            modifiers = event.modifiers()
            command = Qt.KeyboardModifier.ControlModifier
            shift = Qt.KeyboardModifier.ShiftModifier
            if (event.key() == Qt.Key.Key_F and modifiers == command) or (
                event.key() == Qt.Key.Key_G and modifiers in (command, command | shift)
            ):
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event):
        boundary = self._completion.begin_user_edit(event) if self._completion is not None else None
        try:
            self._handle_editor_key(event)
        finally:
            if boundary is not None:
                boundary.endEditBlock()
        if self._completion is not None:
            self._completion.after_key(event)

    def inputMethodEvent(self, event):
        boundary = self._completion.begin_user_edit(event) if self._completion is not None else None
        try:
            super().inputMethodEvent(event)
        finally:
            if boundary is not None:
                boundary.endEditBlock()
        if self._completion is not None:
            self._completion.after_input_method(event)

    def _handle_editor_key(self, event):
        modifiers = event.modifiers()
        command = Qt.KeyboardModifier.ControlModifier
        shift = Qt.KeyboardModifier.ShiftModifier
        if modifiers == command and event.key() == Qt.Key.Key_F:
            self.show_find()
            return
        if modifiers in (command, command | shift) and event.key() == Qt.Key.Key_G:
            self.find_next(backward=bool(modifiers & shift))
            return
        if event.key() == Qt.Key.Key_Escape and self._find_bar and self._find_bar.isVisible():
            self.hide_find()
            return
        if (
            not self.isReadOnly()
            and self._preamble_newlines
            and modifiers in (Qt.KeyboardModifier.NoModifier, shift)
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self._handle_preamble_newline()
        ):
            return
        super().keyPressEvent(event)

    def show_find(self):
        if self._find_bar is None:
            self._find_bar = QFrame(self.viewport())
            self._find_bar.setObjectName("editorFindBar")
            self._find_bar.setFrameShape(QFrame.Shape.StyledPanel)
            self._find_bar.setAutoFillBackground(True)
            layout = QHBoxLayout(self._find_bar)
            layout.setContentsMargins(6, 5, 6, 5)
            layout.setSpacing(4)
            self._find_input = QLineEdit(self._find_bar)
            self._find_input.setPlaceholderText("Find in this file")
            self._find_input.setClearButtonEnabled(True)
            self._find_input.setMinimumWidth(100)
            self._find_input.installEventFilter(self)
            layout.addWidget(self._find_input, 1)
            self._find_status = QLabel(self._find_bar)
            layout.addWidget(self._find_status)
            for text, tooltip, callback in (
                ("↑", "Previous match (Shift+Enter)", lambda: self.find_next(backward=True)),
                ("↓", "Next match (Enter)", self.find_next),
                ("×", "Close find (Escape)", self.hide_find),
            ):
                button = QToolButton(self._find_bar)
                button.setText(text)
                button.setToolTip(tooltip)
                button.setAutoRaise(True)
                button.clicked.connect(callback)
                layout.addWidget(button)
            self._find_input.textChanged.connect(self._find_from_selection)
            self._update_find_style()
        selected = self.textCursor().selectedText()
        if selected and "\u2029" not in selected:
            self._find_input.setText(selected)
        self._find_bar.show()
        self._find_bar.raise_()
        self._position_find_bar()
        self._find_input.setFocus()
        self._find_input.selectAll()

    def hide_find(self):
        if self._find_bar:
            self._find_bar.hide()
        self.setFocus()

    def _find_from_selection(self):
        self.find_next(from_selection=True)

    def find_next(self, checked=False, *, backward=False, from_selection=False):
        if not self._find_bar or not self._find_input.text():
            if self._find_bar:
                self._find_status.clear()
            return
        query = self._find_input.text()
        cursor = self.textCursor()
        if from_selection:
            cursor.setPosition(cursor.selectionStart())
        flags = QTextDocument.FindFlag.FindBackward if backward else QTextDocument.FindFlag(0)
        found = self.document().find(query, cursor, flags)
        wrapped = found.isNull()
        if wrapped:
            boundary = self.document().characterCount() - 1 if backward else 0
            found = self.document().find(query, boundary, flags)
        if found.isNull():
            self._find_status.setText("No matches")
        else:
            self.setTextCursor(found)
            self.ensureCursorVisible()
            self._find_status.setText("Wrapped" if wrapped else "")

    def eventFilter(self, obj, event):
        if self._find_bar and obj is self._find_input:
            if event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape:
                event.accept()
                return True
            if event.type() == QEvent.Type.KeyPress:
                if event.key() == Qt.Key.Key_Escape:
                    self.hide_find()
                    return True
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.find_next(backward=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
                    return True
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_find_bar()

    def _position_find_bar(self):
        if not self._find_bar:
            return
        width = min(430, max(0, self.viewport().width() - 12))
        self._find_bar.setGeometry(max(0, self.viewport().width() - width - 6), 6, width, self._find_bar.sizeHint().height())

    def _update_find_style(self):
        if not self._find_bar:
            return
        background = "#252536" if self._dark_mode else "#F5F5F5"
        foreground = "#CDD6F4" if self._dark_mode else "#333333"
        border = "#45475A" if self._dark_mode else "#D1D5DB"
        self._find_bar.setStyleSheet(
            f"#editorFindBar {{ background: {background}; border: 1px solid {border}; border-radius: 4px; }}"
            f"#editorFindBar QLabel, #editorFindBar QToolButton {{ color: {foreground}; background: transparent; border: none; }}"
            f"#editorFindBar QToolButton:hover {{ background: {border}; }}"
        )

    def _handle_preamble_newline(self) -> bool:
        cursor = self.textCursor()
        if not self._cursor_in_preamble(cursor):
            return False
        cursor.beginEditBlock()
        if cursor.hasSelection():
            cursor.removeSelectedText()
        line_text = cursor.block().text()
        leading_ws = line_text[:len(line_text) - len(line_text.lstrip(" \t"))]
        stripped = line_text.lstrip(" \t")
        if stripped.startswith("#"):
            after_hash = stripped[1:]
            inner_indent = ""
            for char in after_hash:
                if char in (" ", "\t"):
                    inner_indent += char
                else:
                    break
            if not inner_indent:
                inner_indent = " "
            prefix = f"{leading_ws}#{inner_indent}"
        else:
            prefix = f"{leading_ws}# "
        cursor.insertText("\n" + prefix)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        return True

    def _cursor_in_preamble(self, cursor) -> bool:
        block = self.document().firstBlock()
        while block.isValid() and not block.text().strip():
            block = block.next()
        if not block.isValid() or not _METADATA_MARKER.match(block.text()):
            return False
        if cursor.blockNumber() < block.blockNumber():
            return False
        block = block.next()
        while block.isValid() and block.blockNumber() <= cursor.blockNumber():
            if _METADATA_MARKER.match(block.text()):
                return False
            block = block.next()
        return True
