"""
Custom widgets for MakeProject.
- ToggleSwitch: Custom dark mode toggle
- IndentTextEdit: Text editor with line numbers, indent preservation, tab-to-spaces
- LineNumberArea: Line number gutter for the editor
"""

from PyQt6.QtCore import Qt, QEvent, QRect, QSize, pyqtSignal, QPropertyAnimation, QEasingCurve, pyqtProperty, QTimer
from PyQt6.QtGui import QPainter, QColor, QTextCursor, QKeyEvent, QTextFormat
from PyQt6.QtWidgets import (
    QWidget, QPlainTextEdit, QTextEdit, QFrame, QLabel
)
from .styles import theme_colors


class ToggleSwitch(QWidget):
    """Custom toggle switch widget for dark/light mode."""
    
    toggled = pyqtSignal(bool)
    
    def __init__(self, parent=None, checked=True):
        super().__init__(parent)
        self._checked = checked
        self._dark_mode = True
        self._thumb_position = 1.0 if checked else 0.0
        
        self.setFixedSize(44, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        
        # Animation for smooth toggle
        self._animation = QPropertyAnimation(self, b"thumbPosition", self)
        self._animation.setDuration(150)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
    
    def get_thumb_position(self):
        return self._thumb_position
    
    def set_thumb_position(self, pos):
        self._thumb_position = pos
        self.update()
    
    thumbPosition = pyqtProperty(float, get_thumb_position, set_thumb_position)
    
    def isChecked(self):
        return self._checked
    
    def setChecked(self, checked):
        if self._checked != checked:
            self._checked = checked
            self._animate_toggle()
            self.toggled.emit(checked)
    
    def _animate_toggle(self):
        self._animation.stop()
        self._animation.setStartValue(self._thumb_position)
        self._animation.setEndValue(1.0 if self._checked else 0.0)
        self._animation.start()
    
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._checked)
    
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        # Track
        track_rect = self.rect().adjusted(2, 4, -2, -4)
        track_radius = track_rect.height() / 2
        
        colors = theme_colors(self._dark_mode)
        track_color = QColor(colors["accent"] if self._checked else colors["disabled"])
        
        painter.setBrush(track_color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(track_rect, track_radius, track_radius)
        
        # Thumb
        thumb_radius = 8
        thumb_margin = 4
        track_width = self.width() - thumb_margin * 2 - thumb_radius * 2
        thumb_x = thumb_margin + thumb_radius + (track_width * self._thumb_position)
        thumb_y = self.height() / 2
        
        # Thumb shadow
        shadow_color = QColor(0, 0, 0, 40)
        painter.setBrush(shadow_color)
        painter.drawEllipse(int(thumb_x - thumb_radius + 1), int(thumb_y - thumb_radius + 1), 
                          thumb_radius * 2, thumb_radius * 2)
        
        # Thumb
        painter.setBrush(QColor(colors["background"]))
        painter.drawEllipse(int(thumb_x - thumb_radius), int(thumb_y - thumb_radius), 
                          thumb_radius * 2, thumb_radius * 2)


    def set_dark_mode(self, dark_mode):
        self._dark_mode = dark_mode
        self.update()


class LineNumberArea(QWidget):
    """Line number gutter for the code editor."""
    
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
    
    def sizeHint(self):
        return QSize(self.editor.line_number_area_width(), 0)
    
    def paintEvent(self, event):
        self.editor.line_number_area_paint_event(event)


class IndentTextEdit(QPlainTextEdit):
    """
    Text editor with:
    - Line numbers in a slim gutter
    - Tab key inserts spaces
    - Newline preserves current line indentation
    - No line wrapping (for accurate line numbers)
    """
    
    def __init__(self, parent=None, indent_size: int = 2):
        super().__init__(parent)
        
        self.line_number_area = LineNumberArea(self)
        self._indent_size = max(1, indent_size)
        self._comment_prefix = "#"
        self._placeholder_text = ""
        self._placeholder_label = QLabel(self.viewport())
        self._placeholder_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._placeholder_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._placeholder_label.setWordWrap(True)
        self._placeholder_label.hide()
        
        # Theme colors (updated by set_dark_mode)
        self._dark_mode = True
        colors = theme_colors(True)
        self._gutter_bg = QColor(colors["background"])
        self._gutter_fg = QColor(colors["muted"])
        self._current_line_fg = QColor(colors["text"])
        self._error_badge_bg = QColor(colors["error"])
        self._warning_badge_bg = QColor(colors["warning"])
        self._error_line = None
        self._warning_line = None
        
        # Disable line wrapping for accurate line numbers
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.horizontalScrollBar().valueChanged.connect(self._clamp_empty_scroll)
        self.verticalScrollBar().valueChanged.connect(self._clamp_empty_scroll)
        
        # Connect signals
        self.blockCountChanged.connect(self.update_line_number_area_width)
        self.updateRequest.connect(self.update_line_number_area)
        self.cursorPositionChanged.connect(self.highlight_current_line)
        self.textChanged.connect(self._schedule_empty_scroll_reset)
        self.textChanged.connect(self._update_placeholder_visibility)
        
        self.update_line_number_area_width(0)
        self.highlight_current_line()
        self._update_placeholder_style()
    
    def set_dark_mode(self, dark_mode):
        """Update gutter colors and current line highlight for dark/light mode."""
        self._dark_mode = dark_mode
        colors = theme_colors(dark_mode)
        self._gutter_bg = QColor(colors["field"] if self.objectName() == "settingsPreamble" else colors["background"])
        self._gutter_fg = QColor(colors["muted"])
        self._current_line_fg = QColor(colors["text"])
        self._error_badge_bg = QColor(colors["error"])
        self._warning_badge_bg = QColor(colors["warning"])
        self._update_placeholder_style()
        self.update()
        self.line_number_area.update()
        # Re-apply current line highlight with new theme colors
        self.highlight_current_line()

    def setFont(self, font):
        """Override setFont to update line number area when font changes."""
        super().setFont(font)
        # Update line number area width based on new font metrics
        self.update_line_number_area_width(0)
        # Resize the line number area geometry
        cr = self.contentsRect()
        self.line_number_area.setGeometry(
            cr.left(), cr.top(),
            self.line_number_area_width(),
            cr.height()
        )
        # Repaint the line number area
        self.line_number_area.update()
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * self._indent_size)
        self._update_placeholder_style()
    
    def line_number_area_width(self):
        """Calculate the width needed for line numbers."""
        digits = len(str(max(1, self.blockCount())))
        # Minimum 3 digits width, with padding
        digits = max(3, digits)
        space = 8 + self.fontMetrics().horizontalAdvance('9') * digits + 8
        return space
    
    def update_line_number_area_width(self, _):
        """Update the viewport margins to make room for line numbers."""
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)
    
    def update_line_number_area(self, rect, dy):
        """Scroll the line number area when the editor scrolls."""
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(0, rect.y(), 
                                        self.line_number_area.width(), 
                                        rect.height())
        
        if rect.contains(self.viewport().rect()):
            self.update_line_number_area_width(0)
    
    def resizeEvent(self, event):
        """Handle resize to adjust line number area."""
        super().resizeEvent(event)
        cr = self.contentsRect()
        self.line_number_area.setGeometry(QRect(cr.left(), cr.top(),
                                                self.line_number_area_width(), 
                                                cr.height()))
        self._position_placeholder()

    def line_number_area_paint_event(self, event):
        """Paint the line numbers in the gutter."""
        painter = QPainter(self.line_number_area)
        painter.fillRect(event.rect(), self._gutter_bg)

        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())

        current_block = self.textCursor().block().blockNumber()
        highlight_active = self.hasFocus() and not self.isReadOnly()

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                number = str(block_number + 1)
                is_error_line = self._error_line == block_number + 1

                is_warning_line = self._warning_line == block_number + 1

                if is_error_line:
                    badge_radius = 5
                    badge_x = 8
                    badge_y = top + (self.fontMetrics().height() // 2)
                    painter.setBrush(self._error_badge_bg)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(
                        badge_x - badge_radius,
                        badge_y - badge_radius,
                        badge_radius * 2,
                        badge_radius * 2,
                    )
                elif is_warning_line:
                    badge_radius = 5
                    badge_x = 8
                    badge_y = top + (self.fontMetrics().height() // 2)
                    painter.setBrush(self._warning_badge_bg)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(
                        badge_x - badge_radius,
                        badge_y - badge_radius,
                        badge_radius * 2,
                        badge_radius * 2,
                    )

                if highlight_active and block_number == current_block:
                    painter.setPen(self._current_line_fg)
                else:
                    painter.setPen(self._gutter_fg)
                
                painter.drawText(0, top,
                               self.line_number_area.width() - 8,
                               self.fontMetrics().height(),
                               Qt.AlignmentFlag.AlignRight,
                               number)
            
            block = block.next()
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            block_number += 1
    
    def highlight_current_line(self):
        """Highlight the current line with a subtle background."""
        extra_selections = []

        if not self.isReadOnly() and self.hasFocus():
            selection = QTextEdit.ExtraSelection()
            
            line_color = QColor(theme_colors(self._dark_mode)["current_line"])
            
            selection.format.setBackground(line_color)
            selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            selection.cursor = self.textCursor()
            selection.cursor.clearSelection()
            extra_selections.append(selection)
        
        self.setExtraSelections(extra_selections)

        self.line_number_area.update()

    def set_error_line(self, line: int | None):
        if line is not None and line < 1:
            line = None
        if self._error_line == line:
            return
        self._error_line = line
        self.line_number_area.update()

    def set_warning_line(self, line: int | None):
        if line is not None and line < 1:
            line = None
        if self._warning_line == line:
            return
        self._warning_line = line
        self.line_number_area.update()
    
    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride:
            modifiers = event.modifiers()
            if modifiers in (
                Qt.KeyboardModifier.ControlModifier,
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
            ) and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent):
        """Keep native text behavior except for explicit code editor commands."""
        if self.isReadOnly():
            super().keyPressEvent(event)
            return
        modifiers = event.modifiers()
        command = Qt.KeyboardModifier.ControlModifier  # Command on macOS in Qt.
        shift = Qt.KeyboardModifier.ShiftModifier
        alt = Qt.KeyboardModifier.AltModifier
        key = event.key()
        if modifiers in (command, command | shift):
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._insert_line(above=bool(modifiers & shift))
                return
            if key == Qt.Key.Key_L and modifiers == command:
                self._select_line()
                return
            if key == Qt.Key.Key_K and modifiers == command | shift:
                self._delete_lines()
                return
            if modifiers == command:
                actions = {
                    Qt.Key.Key_Backspace: self._delete_to_line_start,
                    Qt.Key.Key_Delete: self._delete_to_line_end,
                    Qt.Key.Key_Slash: self._toggle_comment,
                    Qt.Key.Key_BracketLeft: self._unindent_line,
                    Qt.Key.Key_BracketRight: self._indent_line,
                }
                if key in actions:
                    actions[key]()
                    return
        if modifiers in (alt, alt | shift) and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self._move_lines(-1 if key == Qt.Key.Key_Up else 1, duplicate=bool(modifiers & shift))
            return
        if key == Qt.Key.Key_Backtab or (key == Qt.Key.Key_Tab and modifiers == shift):
            self._unindent_line()
            return
        if key == Qt.Key.Key_Tab and modifiers == Qt.KeyboardModifier.NoModifier:
            cursor = self.textCursor()
            if cursor.hasSelection():
                self._indent_line()
            else:
                self.insertPlainText(" " * (self._indent_size - cursor.positionInBlock() % self._indent_size))
            return
        if key == Qt.Key.Key_Backspace and modifiers == Qt.KeyboardModifier.NoModifier:
            cursor = self.textCursor()
            prefix = cursor.block().text()[:cursor.positionInBlock()]
            if not cursor.hasSelection() and prefix and not prefix.strip(" "):
                count = cursor.positionInBlock() % self._indent_size or self._indent_size
                cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, count)
                cursor.removeSelectedText()
                self.setTextCursor(cursor)
                return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and modifiers in (Qt.KeyboardModifier.NoModifier, shift):
            cursor = self.textCursor()
            cursor.beginEditBlock()
            if cursor.hasSelection():
                cursor.removeSelectedText()
            # Only preserve whitespace to the left of the caret, including at column zero.
            prefix = cursor.block().text()[:cursor.positionInBlock()]
            indent = prefix[:len(prefix) - len(prefix.lstrip(" \t"))]
            cursor.insertText("\n" + indent)
            cursor.endEditBlock()
            self.setTextCursor(cursor)
            return
        super().keyPressEvent(event)

    def setPlaceholderText(self, text: str):
        self._placeholder_text = text or ""
        QPlainTextEdit.setPlaceholderText(self, "")
        self._update_placeholder_visibility()

    def setPlainText(self, text: str):
        super().setPlainText(text)
        self._update_placeholder_visibility()
        # Ensure line number area is properly refreshed after text change
        self.update_line_number_area_width(0)
        cr = self.contentsRect()
        self.line_number_area.setGeometry(
            cr.left(), cr.top(),
            self.line_number_area_width(),
            cr.height()
        )
        self.line_number_area.update()

    def _update_placeholder_style(self):
        color = theme_colors(self._dark_mode)["muted"]
        self._placeholder_label.setStyleSheet(f"color: {color};")
        self._placeholder_label.setFont(self.font())

    def _update_placeholder_visibility(self):
        show = bool(self._placeholder_text) and self.document().isEmpty()
        self._placeholder_label.setVisible(show)
        if show:
            QTimer.singleShot(0, self._position_placeholder)

    def _position_placeholder(self):
        if not self._placeholder_text:
            return
        margin = 8
        available = max(1, self.viewport().width() - (margin * 2))
        height = max(1, self.viewport().height() - (margin * 2))
        self._placeholder_label.setText(self._placeholder_text)
        self._placeholder_label.setGeometry(
            margin,
            margin,
            available,
            height
        )

    def showEvent(self, event):
        super().showEvent(event)
        self._update_placeholder_visibility()
        self._reset_scroll_if_empty()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._reset_scroll_if_empty()
        self.highlight_current_line()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.highlight_current_line()

    def _reset_scroll_if_empty(self):
        if not self.document().isEmpty():
            return
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.setTextCursor(cursor)
        self.horizontalScrollBar().setValue(0)
        self.verticalScrollBar().setValue(0)

    def _schedule_empty_scroll_reset(self):
        if not self.document().isEmpty():
            return
        QTimer.singleShot(0, self._reset_scroll_if_empty)

    def _clamp_empty_scroll(self):
        if not self.document().isEmpty():
            return
        h_scroll = self.horizontalScrollBar()
        v_scroll = self.verticalScrollBar()
        if h_scroll.value() != 0:
            h_scroll.blockSignals(True)
            h_scroll.setValue(0)
            h_scroll.blockSignals(False)
        if v_scroll.value() != 0:
            v_scroll.blockSignals(True)
            v_scroll.setValue(0)
            v_scroll.blockSignals(False)

    @staticmethod
    def _text_length(text):
        """QTextCursor offsets count UTF-16 code units, unlike Python strings."""
        return len(text.encode("utf-16-le")) // 2

    def _line_range(self):
        cursor = self.textCursor()
        first = self.document().findBlock(cursor.selectionStart())
        last = self.document().findBlock(cursor.selectionEnd())
        if cursor.hasSelection() and last.position() == cursor.selectionEnd() and last != first:
            last = last.previous()
        return first, last

    def _edit_prefixes(self, edits):
        """Apply small line edits in one undo step, preserving selection direction."""
        if self.isReadOnly() or not edits:
            return
        original = self.textCursor()
        anchor, position = original.anchor(), original.position()
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        for start, removed, added in sorted(edits, reverse=True):
            cursor.setPosition(start)
            cursor.setPosition(start + removed, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(added)
            length = self._text_length(added)
            def adjusted(value):
                if value < start:
                    return value
                if value >= start + removed:
                    return value + length - removed
                return start + length
            anchor, position = adjusted(anchor), adjusted(position)
        cursor.endEditBlock()
        cursor.setPosition(anchor)
        cursor.setPosition(position, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)

    def _indent_line(self):
        first, last = self._line_range()
        edits = []
        block = first
        while block.isValid() and block.blockNumber() <= last.blockNumber():
            edits.append((block.position(), 0, " " * self._indent_size))
            block = block.next()
        self._edit_prefixes(edits)

    def _unindent_line(self):
        first, last = self._line_range()
        edits = []
        block = first
        while block.isValid() and block.blockNumber() <= last.blockNumber():
            text = block.text()
            count = 1 if text.startswith("\t") else min(self._indent_size, len(text) - len(text.lstrip(" ")))
            if count:
                edits.append((block.position(), count, ""))
            block = block.next()
        self._edit_prefixes(edits)

    def _toggle_comment(self):
        prefix = self._comment_prefix
        if not prefix:
            return
        first, last = self._line_range()
        lines = []
        block = first
        while block.isValid() and block.blockNumber() <= last.blockNumber():
            text = block.text()
            if text.strip() or first == last:
                indent = len(text) - len(text.lstrip(" \t"))
                lines.append((block.position() + indent, text[indent:]))
            block = block.next()
        # A mixed selection is commented as a group; only an entirely commented group is uncommented.
        uncomment = bool(lines) and all(text.startswith(prefix) for _, text in lines)
        edits = []
        for position, text in lines:
            if uncomment:
                count = len(prefix) + int(text[len(prefix):].startswith(" "))
                edits.append((position, count, ""))
            else:
                edits.append((position, 0, prefix + " "))
        self._edit_prefixes(edits)

    def _delete_to_line_start(self):
        cursor = self.textCursor()
        if not cursor.hasSelection():
            if cursor.positionInBlock() == 0:
                cursor.deletePreviousChar()
            else:
                cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self.setTextCursor(cursor)

    def _delete_to_line_end(self):
        cursor = self.textCursor()
        if not cursor.hasSelection():
            if cursor.atBlockEnd():
                cursor.deleteChar()
            else:
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self.setTextCursor(cursor)

    def _select_line(self):
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        if not cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor):
            cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)

    def _insert_line(self, above=False):
        cursor = self.textCursor()
        cursor.clearSelection()
        text = cursor.block().text()
        indent = text[:len(text) - len(text.lstrip(" \t"))]
        cursor.beginEditBlock()
        if above:
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            position = cursor.position()
            cursor.insertText(indent + "\n")
            cursor.setPosition(position + self._text_length(indent))
        else:
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            cursor.insertText("\n" + indent)
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def _delete_lines(self):
        first, last = self._line_range()
        cursor = QTextCursor(self.document())
        cursor.setPosition(first.position())
        if last.next().isValid():
            cursor.setPosition(last.next().position(), QTextCursor.MoveMode.KeepAnchor)
        else:
            cursor.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            if first.position():
                cursor.setPosition(first.position() - 1)
                cursor.setPosition(self.document().characterCount() - 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self.setTextCursor(cursor)

    def _move_lines(self, direction, duplicate=False):
        original = self.textCursor()
        first, last = self._line_range()
        start = first.position()
        end = last.position() + last.length() - 1
        cursor = QTextCursor(self.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        selected = cursor.selectedText().replace("\u2029", "\n")
        if duplicate:
            replacement = selected + "\n" + selected
            new_start = start + (self._text_length(selected) + 1 if direction > 0 else 0)
        else:
            neighbor = first.previous() if direction < 0 else last.next()
            if not neighbor.isValid():
                return
            if direction < 0:
                cursor.setPosition(neighbor.position())
                cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                replacement = selected + "\n" + neighbor.text()
                new_start = neighbor.position()
            else:
                cursor.setPosition(start)
                cursor.setPosition(neighbor.position() + neighbor.length() - 1, QTextCursor.MoveMode.KeepAnchor)
                replacement = neighbor.text() + "\n" + selected
                new_start = start + neighbor.length()
        # A selection ending at the following line's start must stay within the moved lines.
        anchor = min(original.anchor(), end) - start
        position = min(original.position(), end) - start
        cursor.beginEditBlock()
        cursor.insertText(replacement)
        cursor.endEditBlock()
        cursor.setPosition(new_start + anchor)
        cursor.setPosition(new_start + position, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)


class ClickableFrame(QFrame):
    """A QFrame that emits clicked signal."""
    
    clicked = pyqtSignal()
    
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)
