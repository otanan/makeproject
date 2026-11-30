"""
Reusable list item widgets for template panels.
"""

from PyQt6.QtCore import QEvent, QTimer, Qt, QSize, pyqtSignal, QPropertyAnimation, QEasingCurve, pyqtProperty
from PyQt6.QtGui import QFontMetrics, QIcon, QPainter, QPixmap, QPainterPath, QColor
from ..constants import Dimensions, Timing
from .tree_rows import ElidedNameLabel, GuidedTreeRow, TreeIcon, TREE_DISCLOSURE_SIZE, TREE_ICON_SIZE, paint_tree_disclosure, paint_tree_icon
from ..styles import theme_colors
from PyQt6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QFrame,
    QApplication,
    QListWidget,
)


class InlineEdit(QLineEdit):
    """Inline edit with a trailing return-key hint."""

    _return_symbol = "↩"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._initial_focus_pending = False
        self._initial_focus_select_all = True
        self._initial_focus_timer = QTimer(self)
        self._initial_focus_timer.setSingleShot(True)
        self._initial_focus_timer.timeout.connect(self._claim_initial_focus)
        self._base_margins = self.textMargins()
        self._icon_padding = 8
        self._hint_action = None
        self._hint_width = 0
        self._install_return_hint()
        self.textChanged.connect(self._update_return_hint_visibility)

    def request_initial_focus(self, *, select_all=True):
        """Focus a newly shown name field after layout and popup restoration."""
        self._initial_focus_pending = True
        self._initial_focus_select_all = select_all
        QApplication.instance().installEventFilter(self)
        self._initial_focus_timer.start(0)

    def _claim_initial_focus(self):
        if not self._initial_focus_pending or not self.isVisible() or not self.isEnabled():
            return
        if QApplication.activePopupWidget() is not None:
            return
        # A new subfolder may lie below the viewport. Reveal the editing row
        # before assigning focus, without selecting a different library entry.
        row = self.parentWidget()
        ancestor = row
        while ancestor is not None and not isinstance(ancestor, QListWidget):
            ancestor = ancestor.parentWidget()
        if ancestor is not None:
            for index in range(ancestor.count()):
                item = ancestor.item(index)
                if ancestor.itemWidget(item) is row:
                    ancestor.scrollToItem(item)
                    break
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        if self._initial_focus_select_all:
            self.selectAll()
        if self.hasFocus():
            self._initial_focus_pending = False
            QApplication.instance().removeEventFilter(self)

    def eventFilter(self, obj, event):
        if self._initial_focus_pending and event.type() in (
            QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WindowActivate,
        ):
            self._initial_focus_timer.start(0)
        # This filter observes application events while focus is pending.
        # QLineEdit's own filter must not process another widget's events.
        return False

    def _install_return_hint(self):
        icon = self._build_return_icon()
        self._hint_action = self.addAction(
            icon, QLineEdit.ActionPosition.TrailingPosition
        )
        self._hint_action.setEnabled(False)
        self._hint_action.setVisible(True)
        self._update_return_hint_visibility()

    def _build_return_icon(self) -> QIcon:
        metrics = QFontMetrics(self.font())
        text_width = metrics.horizontalAdvance(self._return_symbol)
        text_height = metrics.height()
        self._hint_width = text_width

        pixmap = QPixmap(text_width + 2, text_height + 2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self.palette().color(self.palette().ColorRole.PlaceholderText))
        painter.drawText(
            pixmap.rect(),
            Qt.AlignmentFlag.AlignCenter,
            self._return_symbol,
        )
        painter.end()

        return QIcon(pixmap)

    def _update_return_hint_visibility(self):
        if not self._hint_action:
            return
        left = self._base_margins.left()
        top = self._base_margins.top()
        right = self._base_margins.right()
        bottom = self._base_margins.bottom()
        available = self.width() - left - right - self._icon_padding - self._hint_width
        text_width = QFontMetrics(self.font()).horizontalAdvance(self.text())
        visible = text_width < available
        self._hint_action.setVisible(visible)
        if visible:
            margin_right = max(right, self._hint_width + self._icon_padding)
            self.setTextMargins(left, top, margin_right, bottom)
        else:
            self.setTextMargins(left, top, right, bottom)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_return_hint_visibility()

    def changeEvent(self, event):
        from PyQt6.QtCore import QEvent
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.FontChange):
            if self._hint_action:
                self._hint_action.setIcon(self._build_return_icon())
                self._update_return_hint_visibility()


class TemplateListItem(GuidedTreeRow):
    """Template list row with optional inline edit and unsaved indicator."""

    delete_clicked = pyqtSignal(str)  # template name
    rename_requested = pyqtSignal(str)  # template name
    name_edited = pyqtSignal(str, str)  # old_name, new_name
    name_canceled = pyqtSignal(str)  # old_name

    def __init__(
        self,
        name: str,
        *,
        editable: bool = False,
        placeholder: str = "Template name...",
        badge_text: str = "",
        badge_tooltip: str = "",
        auto_confirm_on_focus_out: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self._name = name
        if not editable:
            # Route row selection/dragging consistently through the list viewport.
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._has_unsaved = False
        self._editable = editable
        self._edit_finished = False
        self._auto_confirm_on_focus_out = auto_confirm_on_focus_out
        self._tooltip_loaded = False  # Lazy tooltip loading flag

        layout = QHBoxLayout(self)
        # Controls the indentation of all items
        layout.setContentsMargins(Dimensions.LIST_ITEM_BASE_INDENT, 0, 0, 0)
        layout.setSpacing(4)

        self._disclosure_space = QWidget(self)
        self._disclosure_space.setFixedWidth(TREE_ICON_SIZE)
        self._disclosure_space.hide()
        layout.addWidget(self._disclosure_space)
        self.file_icon = TreeIcon("file", self)
        self.file_icon.hide()
        layout.addWidget(self.file_icon)

        # Unsaved indicator dot
        self.dot_label = QLabel("●")
        self.dot_label.setFixedWidth(12)
        self.dot_label.setProperty("class", "accent")
        self.dot_label.setVisible(False)
        layout.addWidget(self.dot_label)

        # Name label or inline edit
        if editable:
            self.name_edit = InlineEdit()
            self.name_edit.setPlaceholderText(placeholder)
            self.name_edit.setProperty("class", "inlineEdit")
            self.name_edit.installEventFilter(self)
            self.name_edit.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Preferred
            )
            layout.addWidget(self.name_edit)
            self.name_label = None
        else:
            self.name_label = ElidedNameLabel(name)
            self.name_label.setTextFormat(Qt.TextFormat.PlainText)
            self.name_label.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Preferred
            )
            layout.addWidget(self.name_label)
            self.name_edit = None

        self.badge_label = QLabel(badge_text or "", self)
        self.badge_label.setProperty("class", "tokenBadge")
        if badge_tooltip:
            self.badge_label.setToolTip(badge_tooltip)
        self.badge_label.setVisible(bool(badge_text) and not editable)
        layout.addWidget(self.badge_label)

        # Maintain consistent row height (previously set by delete button)
        self.setFixedHeight(28)

    def sizeHint(self):
        return QSize(0 if self._tree_enabled else super().sizeHint().width(), self.height())

    def set_tree_position(self, depth, *, ancestor_continuations=(), last_child=True):
        super().set_tree_position(depth, ancestor_continuations=ancestor_continuations, last_child=last_child)
        self._disclosure_space.hide()
        self.file_icon.show()
        self.file_icon.set_unsaved(self._has_unsaved)
        self.dot_label.hide()

    def enterEvent(self, event):
        """Load tooltip lazily on first hover to avoid loading all templates during list refresh."""
        if not self._tooltip_loaded and self._name:
            self._tooltip_loaded = True
            # Import here to avoid circular dependency
            from .. import library
            from ..template_engine import parse_template_metadata

            content = library.load_project_template(self._name)
            if content:
                # Try to get description from metadata first
                metadata = parse_template_metadata(content)
                if metadata and metadata.description:
                    self.setToolTip(metadata.description)
                else:
                    # Fall back to first comment line
                    lines = content.splitlines()
                    if lines:
                        first_line = lines[0].strip()
                        if first_line.startswith("#") and not first_line.lstrip().startswith("# ---"):
                            tooltip = first_line.lstrip("#").strip()
                            if tooltip:
                                self.setToolTip(tooltip)
        super().enterEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not self._editable:
            self.rename_requested.emit(self._name)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if obj == self.name_edit:
            if event.type() == QEvent.Type.KeyPress:
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._confirm_or_cancel()
                    return True
                if event.key() == Qt.Key.Key_Escape:
                    self._cancel_edit()
                    return True
            elif event.type() == QEvent.Type.FocusOut:
                if (self._auto_confirm_on_focus_out and event.reason() not in (
                    Qt.FocusReason.PopupFocusReason, Qt.FocusReason.ActiveWindowFocusReason,
                )):
                    self._confirm_or_cancel()
        return super().eventFilter(obj, event)

    def _confirm_or_cancel(self):
        if self._edit_finished or not self.name_edit:
            return
        new_name = self.name_edit.text().strip()
        self._edit_finished = True
        if new_name:
            self.name_edited.emit(self._name, new_name)
        else:
            self.name_canceled.emit(self._name)

    def _cancel_edit(self):
        if self._edit_finished:
            return
        self._edit_finished = True
        if self.name_edit:
            self.name_canceled.emit(self._name)

    def set_unsaved(self, unsaved: bool):
        """Show or hide the unsaved indicator dot."""
        self._has_unsaved = unsaved
        self.file_icon.set_unsaved(unsaved)
        self.dot_label.setVisible(unsaved and not self._tree_enabled)

    def get_name(self) -> str:
        if self._editable and self.name_edit:
            return self.name_edit.text().strip()
        return self._name

    def focus_edit(self):
        if self.name_edit:
            self.name_edit.request_initial_focus()


class _FolderCreateButton(QPushButton):
    """An outline folder action matching the adjacent guided-tree icons."""

    def __init__(self, parent):
        super().__init__(parent)
        self._dark_mode = True
        self.setAccessibleName("New folder")

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.translate((self.width() - TREE_ICON_SIZE) / 2, (self.height() - TREE_ICON_SIZE) / 2)
        paint_tree_icon(painter, "folder", dark_mode=self._dark_mode)


class AddTemplateButton(QWidget):
    """Row widget for the + button and folder button below template lists."""

    clicked = pyqtSignal()
    folder_clicked = pyqtSignal()

    def __init__(self, show_folder_button: bool = True, parent=None):
        super().__init__(parent)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(Dimensions.LIST_ITEM_BASE_INDENT, 0, 0, 0)
        layout.setSpacing(4)

        self.add_btn = QPushButton("+", self)
        self.add_btn.setFixedSize(28, 28)
        self.add_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.add_btn.setProperty("class", "addButton")
        self.add_btn.setToolTip("Create new template")
        self.add_btn.clicked.connect(self.clicked.emit)
        layout.addWidget(self.add_btn)

        # Parent before setVisible: an unparented visible button briefly opens
        # its own native window and steals activation from the name field.
        self.folder_btn = _FolderCreateButton(self)
        self.folder_btn.setFixedSize(28, 28)
        self.folder_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.folder_btn.setProperty("class", "addButton")
        self.folder_btn.setToolTip("Create new folder")
        self.folder_btn.clicked.connect(self.folder_clicked.emit)
        self.folder_btn.setVisible(show_folder_button)
        layout.addWidget(self.folder_btn)

        layout.addStretch(1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.add_btn.height())
        self.setMinimumWidth(0)

    def sizeHint(self):
        return QSize(0, self.add_btn.height())

    def minimumSizeHint(self):
        return QSize(0, self.add_btn.height())

    def set_dark_mode(self, dark_mode):
        self.folder_btn._dark_mode = dark_mode
        self.folder_btn.update()


class DisclosureTriangle(QWidget):
    """Animated disclosure triangle that rotates smoothly."""

    clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(TREE_DISCLOSURE_SIZE, TREE_ICON_SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rotation = 0.0  # 0 = right (collapsed), 90 = down (expanded)
        self._dark_mode = True
        self._animation = QPropertyAnimation(self, b"rotation")
        self._animation.setDuration(Timing.FOLDER_EXPAND_ANIMATION_MS)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    @pyqtProperty(float)
    def rotation(self):
        return self._rotation

    @rotation.setter
    def rotation(self, value):
        self._rotation = value
        self.update()

    def set_expanded(self, expanded: bool, animate: bool = True):
        """Set the expanded state with optional animation."""
        target_rotation = 90.0 if expanded else 0.0
        if animate:
            self._animation.stop()
            self._animation.setStartValue(self._rotation)
            self._animation.setEndValue(target_rotation)
            self._animation.start()
        else:
            self._rotation = target_rotation
            self.update()

    def set_dark_mode(self, dark_mode: bool):
        self._dark_mode = dark_mode
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        paint_tree_disclosure(painter, self._rotation, self._dark_mode)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        event.accept()


class FolderListItem(GuidedTreeRow):
    """Collapsible folder row for template lists."""

    delete_clicked = pyqtSignal(str)  # folder name
    name_edited = pyqtSignal(str, str)  # old_name, new_name
    name_canceled = pyqtSignal(str)  # old_name
    toggled = pyqtSignal(str, bool)  # folder name, expanded

    def __init__(
        self,
        name: str,
        *,
        editable: bool = False,
        placeholder: str = "Folder name...",
        expanded: bool = True,
        auto_confirm_on_focus_out: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self._name = name
        if not editable:
            # Let the list handle every part of the row consistently, including
            # the chevron, selection, context menus, and drag initiation.
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._editable = editable
        self._expanded = expanded
        self._edit_finished = False
        self._auto_confirm_on_focus_out = auto_confirm_on_focus_out
        self._dark_mode = True

        layout = QHBoxLayout(self)
        # Same indentation as TemplateListItem
        layout.setContentsMargins(Dimensions.LIST_ITEM_BASE_INDENT, 0, 0, 0)
        layout.setSpacing(4)

        # Disclosure triangle
        self.disclosure_btn = DisclosureTriangle()
        self.disclosure_btn.set_expanded(expanded, animate=False)
        self.disclosure_btn.set_dark_mode(self._dark_mode)
        self.disclosure_btn.clicked.connect(self._toggle_expanded)
        layout.addWidget(self.disclosure_btn)

        # Folder icon
        self.folder_icon = TreeIcon("folder", self)
        self.folder_icon.set_expanded(expanded)
        layout.addWidget(self.folder_icon)

        # Name label or inline edit
        if editable:
            self.name_edit = InlineEdit()
            self.name_edit.setPlaceholderText(placeholder)
            self.name_edit.setProperty("class", "inlineEdit")
            self.name_edit.installEventFilter(self)
            self.name_edit.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Preferred
            )
            layout.addWidget(self.name_edit)
            self.name_label = None
        else:
            self.name_label = ElidedNameLabel(name)
            self.name_label.setTextFormat(Qt.TextFormat.PlainText)
            self.name_label.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Preferred
            )
            layout.addWidget(self.name_label)
            self.name_edit = None

        self.count_label = QLabel()
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.count_label.hide()
        layout.addWidget(self.count_label)
        self.set_tree_position(0)
        self.set_dark_mode(True)

    def sizeHint(self):
        return QSize(0, self.height())

    def set_file_count(self, count):
        count = max(0, int(count))
        self.count_label.setText(str(count))
        self.count_label.setToolTip(f"{count} template{'s' if count != 1 else ''} in this folder")
        self.count_label.setVisible(not self._editable)

    def _update_disclosure_icon(self):
        """Update the disclosure triangle based on expanded state."""
        self.disclosure_btn.set_expanded(self._expanded, animate=True)
        self.folder_icon.set_expanded(self._expanded)

    def set_dark_mode(self, dark_mode: bool):
        """Update colors for dark/light mode."""
        super().set_dark_mode(dark_mode)
        self.disclosure_btn.set_dark_mode(dark_mode)
        color = theme_colors(dark_mode)["muted"]
        self.count_label.setStyleSheet(f"color: {color}; font-size: 11px; background: transparent;")

    def _toggle_expanded(self):
        self._expanded = not self._expanded
        self._update_disclosure_icon()
        self.toggled.emit(self._name, self._expanded)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool):
        if self._expanded != expanded:
            self._expanded = expanded
            self.disclosure_btn.set_expanded(expanded, animate=False)
            self.folder_icon.set_expanded(expanded)

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if obj == self.name_edit:
            if event.type() == QEvent.Type.KeyPress:
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._confirm_or_cancel()
                    return True
                if event.key() == Qt.Key.Key_Escape:
                    self._cancel_edit()
                    return True
            elif event.type() == QEvent.Type.FocusOut:
                if (self._auto_confirm_on_focus_out and event.reason() not in (
                    Qt.FocusReason.PopupFocusReason, Qt.FocusReason.ActiveWindowFocusReason,
                )):
                    self._confirm_or_cancel()
        return super().eventFilter(obj, event)

    def _confirm_or_cancel(self):
        if self._edit_finished or not self.name_edit:
            return
        new_name = self.name_edit.text().strip()
        self._edit_finished = True
        if new_name:
            self.name_edited.emit(self._name, new_name)
        else:
            self.name_canceled.emit(self._name)

    def _cancel_edit(self):
        if self._edit_finished:
            return
        self._edit_finished = True
        if self.name_edit:
            self.name_canceled.emit(self._name)

    def get_name(self) -> str:
        if self._editable and self.name_edit:
            return self.name_edit.text().strip()
        return self._name

    def focus_edit(self):
        if self.name_edit:
            self.name_edit.request_initial_focus()


class DropIndicator(QFrame):
    """Visual indicator shown when dragging items."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(2)
        self.setObjectName("dropIndicator")
        self.hide()


class FolderDropTarget(QFrame):
    """Visual overlay shown when dragging over a folder."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("folderDropTarget")
        self.hide()
