"""Native preview hierarchy painted with the template libraries' Guided tree style."""

from PyQt6.QtCore import QModelIndex, QPersistentModelIndex, QPoint, QRect, QSize, Qt
from PyQt6.QtGui import QIcon, QPalette
from PyQt6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget

from ..constants import Dimensions
from .tree_rows import (
    TREE_DISCLOSURE_SIZE, TREE_GAP, TREE_ICON_SIZE, TREE_INDENT,
    paint_tree_disclosure, paint_tree_guides, paint_tree_icon,
    tree_muted_color, tree_row_height,
)


ROLE_FOLDER = Qt.ItemDataRole.UserRole + 1
ROLE_EMPTY = Qt.ItemDataRole.UserRole + 2
ROLE_FILE_COUNT = Qt.ItemDataRole.UserRole + 3


def _hierarchy(index):
    ancestors = []
    parent = index.parent()
    while parent.isValid():
        ancestors.append(parent)
        parent = parent.parent()
    ancestors.reverse()

    def has_next_sibling(node):
        return node.row() + 1 < node.model().rowCount(node.parent())

    # Each guide joins the children of its parent. The top-level ancestor has
    # no guide of its own; its child's siblings determine the outermost spine.
    return len(ancestors), tuple(has_next_sibling(node) for node in ancestors[1:]), not has_next_sibling(index)


class GuidedPreviewDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        self.initStyleOption(option, index)
        depth, _, _ = _hierarchy(index)
        width = option.fontMetrics.horizontalAdvance(option.text) + Dimensions.LIST_ITEM_BASE_INDENT
        width += depth * TREE_INDENT + TREE_ICON_SIZE + TREE_GAP + 16
        if index.data(ROLE_FOLDER):
            width += TREE_DISCLOSURE_SIZE + TREE_GAP
        return QSize(width, tree_row_height(option.fontMetrics))

    def paint(self, painter, option, index):
        view = self.parent()
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        depth, ancestors, last_child = _hierarchy(index)
        folder = bool(index.data(ROLE_FOLDER))
        empty = bool(index.data(ROLE_EMPTY))
        base_x = option.rect.left() - depth * TREE_INDENT

        # Let Qt paint the existing theme's full-width selection/hover background.
        background = QStyleOptionViewItem(styled)
        background.rect = QRect(0, option.rect.top(), view.viewport().width(), option.rect.height())
        background.text = ''
        background.icon = QIcon()
        view.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, background, painter, view)

        painter.save()
        painter.translate(base_x, option.rect.top())
        paint_tree_guides(painter, depth, ancestors, last_child, folder=folder,
                          height=option.rect.height(), dark_mode=view.dark_mode,
                          selected=bool(styled.state & QStyle.StateFlag.State_Selected))
        control_x = Dimensions.LIST_ITEM_BASE_INDENT + depth * TREE_INDENT
        icon_x = control_x + TREE_DISCLOSURE_SIZE + TREE_GAP if folder else control_x
        icon_y = (option.rect.height() - TREE_ICON_SIZE) / 2
        if folder:
            painter.save()
            painter.translate(control_x, icon_y)
            paint_tree_disclosure(painter, 90 if view.isExpanded(index) else 0, view.dark_mode)
            painter.restore()
        if not empty:
            painter.save()
            painter.translate(icon_x, icon_y)
            paint_tree_icon(painter, 'folder' if folder else 'file',
                            expanded=view.isExpanded(index), dark_mode=view.dark_mode)
            painter.restore()

        text_x = icon_x if empty else icon_x + TREE_ICON_SIZE + TREE_GAP
        right = view.viewport().width() - base_x - 8
        count = index.data(ROLE_FILE_COUNT)
        painter.setFont(styled.font)
        if folder and count is not None:
            count_text = str(count)
            count_width = styled.fontMetrics.horizontalAdvance(count_text)
            painter.setPen(tree_muted_color(view.dark_mode))
            painter.drawText(QRect(int(right - count_width), 0, count_width, option.rect.height()),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, count_text)
            right -= count_width + 12
        if empty:
            color = tree_muted_color(view.dark_mode)
        elif styled.state & QStyle.StateFlag.State_Selected:
            color = styled.palette.color(QPalette.ColorRole.HighlightedText)
        else:
            color = styled.palette.color(QPalette.ColorRole.Text)
        painter.setPen(color)
        text_rect = QRect(int(text_x), 0, max(0, int(right - text_x)), option.rect.height())
        text = styled.fontMetrics.elidedText(styled.text, Qt.TextElideMode.ElideRight, text_rect.width())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()


class GuidedPreviewTree(QTreeWidget):
    """Use native tree storage/navigation with one predictable folder-click route."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dark_mode = True
        self._pressed_folder = QPersistentModelIndex()
        self._press_position = QPoint()
        self.setHeaderHidden(True)
        self.setIndentation(TREE_INDENT)
        self.setRootIsDecorated(False)
        self.setAnimated(False)
        self.setExpandsOnDoubleClick(False)
        self.setUniformRowHeights(True)
        self.setItemDelegate(GuidedPreviewDelegate(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.itemExpanded.connect(lambda _item: self.viewport().update())
        self.itemCollapsed.connect(lambda _item: self.viewport().update())

    def set_dark_mode(self, dark_mode):
        self.dark_mode = dark_mode
        self.viewport().update()

    def drawBranches(self, painter, rect, index):
        # The delegate draws branches using the same helper as GuidedTreeRow.
        pass

    def mousePressEvent(self, event):
        self._pressed_folder = QPersistentModelIndex()
        index = self.indexAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and index.data(ROLE_FOLDER):
            self._pressed_folder = QPersistentModelIndex(index)
            self._press_position = event.position().toPoint()
            self.setCurrentIndex(index)
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed = self._pressed_folder
        self._pressed_folder = QPersistentModelIndex()
        if event.button() == Qt.MouseButton.LeftButton and pressed.isValid():
            index = self.indexAt(event.position().toPoint())
            if (index == pressed and
                    (event.position().toPoint() - self._press_position).manhattanLength() < QApplication.startDragDistance()):
                index = QModelIndex(pressed)
                self.setExpanded(index, not self.isExpanded(index))
                self.itemClicked.emit(self.itemFromIndex(index), index.column())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and index.data(ROLE_FOLDER):
            self._pressed_folder = QPersistentModelIndex()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
