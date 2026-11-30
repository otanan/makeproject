"""Keyboard-friendly completion popup for MakeProject's code editors."""

import sys
import re

from PyQt6.QtCore import QEvent, QModelIndex, QObject, QSize, Qt, QTimer
from PyQt6.QtGui import QPalette, QStandardItem, QStandardItemModel, QTextCursor
from PyQt6.QtWidgets import QApplication, QCompleter, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ..completion import get_completions
from .completion_context import YamlScalarContext


ITEM_ROLE = Qt.ItemDataRole.UserRole
DETAIL_ROLE = Qt.ItemDataRole.UserRole + 1


class CompletionDelegate(QStyledItemDelegate):
    """Keep paths readable, with a muted description on a second line."""

    def sizeHint(self, option, index):
        return QSize(360, option.fontMetrics.height() * 2 + 10)

    def paint(self, painter, option, index):
        background = QStyleOptionViewItem(option)
        self.initStyleOption(background, index)
        background.text = ""
        option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, background, painter, option.widget)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        color = option.palette.color(QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text)
        painter.save()
        painter.setFont(option.font)
        painter.setPen(color)
        rect = option.rect.adjusted(9, 4, -9, -4)
        height = option.fontMetrics.height()
        label = option.fontMetrics.elidedText(index.data() or "", Qt.TextElideMode.ElideMiddle, rect.width())
        painter.drawText(rect.left(), rect.top() + option.fontMetrics.ascent(), label)
        color.setAlpha(190)
        painter.setPen(color)
        detail = option.fontMetrics.elidedText(index.data(DETAIL_ROLE) or "", Qt.TextElideMode.ElideRight, rect.width())
        painter.drawText(rect.left(), rect.top() + height + option.fontMetrics.ascent(), detail)
        painter.restore()


class EditorCompletion(QObject):
    def __init__(self, editor, provider, *, yaml_mode=False):
        super().__init__(editor)
        self.editor = editor
        self.viewport = editor.viewport()
        self.provider = provider
        self.yaml_mode = yaml_mode
        self._scalar_context = None
        self._result = None
        self._anchor = None
        self._updating = False
        self._separate_next_edit = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self.show)
        self.model = QStandardItemModel(self)
        self.completer = QCompleter(self.model, self)
        self.completer.setWidget(editor)
        self.completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.completer.setMaxVisibleItems(7)
        self.completer.setWrapAround(True)
        self.completer.activated[QModelIndex].connect(self._activate)
        self.popup = self.completer.popup()
        self.popup.setObjectName("completionPopup")
        self.popup.setItemDelegate(CompletionDelegate(self.popup))
        self.popup.setUniformItemSizes(True)
        # Installed after QCompleter so explicit keys never become document edits.
        editor.installEventFilter(self)
        self.viewport.installEventFilter(self)
        self.popup.installEventFilter(self)
        # Document signals also fire when the editor's widget signals are
        # blocked while switching project templates.
        editor.document().contentsChanged.connect(self.hide)
        editor.cursorPositionChanged.connect(self._cursor_changed)
        editor.verticalScrollBar().valueChanged.connect(self.hide)
        editor.horizontalScrollBar().valueChanged.connect(self.hide)
        self.set_dark_mode(editor._dark_mode)

    @staticmethod
    def is_trigger(event):
        # Qt maps ControlModifier to Command on macOS; physical Control is Meta.
        modifiers = {Qt.KeyboardModifier.ControlModifier}
        if sys.platform == "darwin":
            modifiers.add(Qt.KeyboardModifier.MetaModifier)
        return event.key() == Qt.Key.Key_Space and event.modifiers() in modifiers

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            trigger = self.is_trigger(event)
            # macOS marks ordinary arrow keys as keypad keys. This flag
            # describes the key's location, not a held shortcut modifier.
            modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            plain = modifiers == Qt.KeyboardModifier.NoModifier
            popup_key = self.popup.isVisible() and plain and event.key() in (
                Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown,
                Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab, Qt.Key.Key_Escape,
            )
            if trigger or popup_key:
                event.accept()
                if event_type == QEvent.Type.ShortcutOverride:
                    return True
                if trigger:
                    self.show(manual=True)
                elif event.key() == Qt.Key.Key_Escape:
                    self.hide()
                elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                    self._activate(self.popup.currentIndex())
                else:
                    step = -1 if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_PageUp) else 1
                    if event.key() in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                        step *= 7
                    count = self.model.rowCount()
                    if count:
                        row = (self.popup.currentIndex().row() + step) % count
                        index = self.completer.completionModel().index(row, 0)
                        self.popup.setCurrentIndex(index)
                        self.popup.scrollTo(index)
                return True
            if event_type == QEvent.Type.KeyPress and self.popup.isVisible() and not plain:
                self.hide()
                if watched is self.popup:
                    QApplication.sendEvent(self.editor, event)
                    return True
        if watched is self.editor:
            if event_type in (QEvent.Type.Hide, QEvent.Type.Close):
                self.hide()
            elif event_type == QEvent.Type.FocusOut and event.reason() != Qt.FocusReason.PopupFocusReason:
                self.hide()
        elif watched is self.viewport and event_type in (QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
            self.hide()
        return super().eventFilter(watched, event)

    def begin_user_edit(self, event):
        """Keep the next typed edit separate from the accepted completion."""
        if not self._separate_next_edit or self.editor.isReadOnly():
            return None
        if event.type() == QEvent.Type.InputMethod:
            changes_text = bool(event.commitString())
        else:
            changes_text = (
                not event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
                and ((event.text() and event.text().isprintable())
                     or event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete))
            )
        if not changes_text:
            return None
        self._separate_next_edit = False
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        return cursor

    def after_key(self, event):
        if self.editor.isReadOnly():
            return
        # Shortcuts, navigation, and completion acceptance must not reopen it.
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
            self.hide()
            return
        if (event.text() and event.text().isprintable()) or event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self._timer.start(120)
        else:
            self.hide()

    def after_input_method(self, event):
        if event.commitString() and not self.editor.isReadOnly():
            self._timer.start(120)

    def _cursor_changed(self):
        if not self._updating:
            self.hide()

    def hide(self, *_args):
        self._timer.stop()
        self.popup.hide()
        self._result = None
        self._anchor = None

    def show(self, *, manual=False):
        self._timer.stop()
        cursor = self.editor.textCursor()
        if self.editor.isReadOnly() or not self.editor.hasFocus() or cursor.hasSelection():
            self.hide()
            return
        line = cursor.block().text()
        # QTextCursor positions count UTF-16 units; the pure parser uses Python characters.
        prefix = line.encode("utf-16-le")[:cursor.positionInBlock() * 2].decode("utf-16-le")
        token_context = bool(re.search(r"\{\s*(?:m(?:p(?:\.[A-Za-z]*)?)?(?:\s*:[^{}]*)?|)$", prefix, re.IGNORECASE))
        if not manual and not re.search(r"\{\s*m", prefix, re.IGNORECASE):
            token_context = False
        if not token_context and not self.yaml_mode:
            self.hide()
            return
        inside_scalar = False
        if self.yaml_mode:
            if self._scalar_context is None:
                self._scalar_context = YamlScalarContext(self.editor.document(), self)
            inside_scalar = self._scalar_context.is_in_scalar(cursor.block())
        if inside_scalar and not token_context:
            self.hide()
            return
        yaml_context = self.yaml_mode and not inside_scalar
        previous = []
        if yaml_context:
            block = cursor.block().previous()
            while block.isValid() and len(previous) < 256:
                previous.append(block.text())
                block = block.previous()
            previous.reverse()
        try:
            context = dict(yaml_mode=yaml_context, preceding_lines=previous, manual=manual)
            result = get_completions(line, len(prefix), **context)
            path_context = yaml_context and re.match(
                r"^\s*(?:-\s*)?(?:file_template|folder_template|project_template|template)\s*:", prefix,
            )
            if token_context or path_context:
                data = self.provider(force=manual) if self.provider else {}
                result = get_completions(line, len(prefix), **context, **data)
        except OSError:
            # A disconnected library drive should never interfere with typing.
            self.hide()
            return
        if result is None or not result.items:
            self.hide()
            return
        items = [item for item in result.items if manual or item.insert_text != line[result.start:result.end]]
        if not items:
            self.hide()
            return
        self._result = result
        self._anchor = (self.editor.document().revision(), cursor.position(), cursor.block().position(), line)
        self._updating = True
        try:
            self.model.clear()
            for item in items:
                row = QStandardItem(item.label)
                row.setData(item, ITEM_ROLE)
                row.setData(item.detail, DETAIL_ROLE)
                row.setToolTip(item.detail)
                self.model.appendRow(row)
            self.completer.setCompletionPrefix("")
            rect = self.editor.cursorRect()
            rect.setWidth(min(500, max(300, self.editor.viewport().width())))
            self.completer.complete(rect)
            self.popup.setCurrentIndex(self.completer.completionModel().index(0, 0))
        finally:
            self._updating = False

    def _activate(self, index):
        result, anchor = self._result, self._anchor
        item = index.data(ITEM_ROLE) if index.isValid() else None
        cursor = self.editor.textCursor()
        if (item is None or result is None or anchor is None or self.editor.isReadOnly()
                or self.editor.document().revision() != anchor[0] or cursor.position() != anchor[1]):
            self.hide()
            return
        _, _, block_position, line = anchor
        start = block_position + len(line[:result.start].encode("utf-16-le")) // 2
        end = block_position + len(line[:result.end].encode("utf-16-le")) // 2
        self.hide()
        cursor.beginEditBlock()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(item.insert_text)
        if item.cursor_offset is not None:
            offset = len(item.insert_text[:item.cursor_offset].encode("utf-16-le")) // 2
            cursor.setPosition(start + offset)
        cursor.endEditBlock()
        # Qt otherwise merges subsequent typing into this replacement's undo
        # group. Begin a fresh group when the user next edits the text.
        self._separate_next_edit = True
        self.editor.setTextCursor(cursor)
        self.editor.ensureCursorVisible()
        self.editor.setFocus()
        if result.kind == "keyword":
            self._timer.start(0)

    def set_dark_mode(self, dark_mode):
        background = "#252536" if dark_mode else "#FFFFFF"
        foreground = "#CDD6F4" if dark_mode else "#1A1A2E"
        border = "#45475A" if dark_mode else "#D1D5DB"
        selected = "#23514E" if dark_mode else "#CCF3EB"
        self.popup.setStyleSheet(
            f"QListView {{ background: {background}; color: {foreground}; border: 1px solid {border};"
            f"selection-background-color: {selected}; selection-color: {foreground}; padding: 3px; }}"
        )
