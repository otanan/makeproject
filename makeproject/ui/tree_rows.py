"""Shared geometry and lightweight painting for template library tree rows."""

from math import ceil, isfinite

from PyQt6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QStyle, QStyleOption, QWidget

from ..constants import Dimensions
from ..styles import theme_colors


TREE_INDENT = 26
TREE_ICON_SIZE = 16
TREE_DISCLOSURE_SIZE = 12
TREE_GAP = 5
TREE_ROW_HEIGHT = 30


def tree_row_height(font_metrics):
    return max(TREE_ROW_HEIGHT, font_metrics.height() + 10)


def tree_icon_color(dark_mode):
    return QColor(theme_colors(dark_mode)["muted"])


def tree_guide_color(dark_mode, selected=False):
    # Structural borders are too faint over the green selection background.
    return QColor(theme_colors(dark_mode)["muted" if selected else "border"])


def tree_muted_color(dark_mode):
    return QColor(theme_colors(dark_mode)["muted"])


def tree_drop_peer_color(dark_mode):
    """The approved Shared tint stays softer than the active selection."""
    return QColor("#2e3d38" if dark_mode else "#e1ede8")


def create_tree_drag_pixmap(name, kind, dark_mode, font, device_pixel_ratio=1.0):
    """Build a compact neutral label instead of dragging a selected-row image."""
    ratio = float(device_pixel_ratio)
    if not isfinite(ratio) or ratio <= 0:
        ratio = 1.0
    label_font = QFont(font)
    label_font.setWeight(QFont.Weight.Normal)
    metrics = QFontMetrics(label_font)
    label = metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, 240)
    icon_size = 14
    padding, gap = 6, 5
    width = padding * 2 + icon_size + gap + metrics.horizontalAdvance(label)
    height = max(icon_size, metrics.height()) + 8
    pixmap = QPixmap(ceil(width * ratio), ceil(height * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    colors = theme_colors(dark_mode)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(colors["sidebar"]))
    painter.drawRoundedRect(QRectF(0, 0, width, height), 3, 3)
    painter.save()
    painter.translate(padding, (height - icon_size) / 2)
    painter.scale(icon_size / TREE_ICON_SIZE, icon_size / TREE_ICON_SIZE)
    paint_tree_icon(painter, kind, dark_mode=dark_mode)
    painter.restore()
    painter.setFont(label_font)
    painter.setPen(QColor(colors["text"]))
    painter.drawText(
        QRectF(padding + icon_size + gap, 0, metrics.horizontalAdvance(label), height),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
        label,
    )
    painter.end()
    return pixmap


def paint_tree_icon(painter, kind, *, expanded=False, unsaved=False, dark_mode=True):
    """Paint a library or preview icon in the same 16-pixel coordinate space."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(tree_icon_color(dark_mode), 1.15)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    outline = QPainterPath()
    if kind == "file":
        outline.moveTo(3, 1.5)
        outline.lineTo(9, 1.5)
        outline.lineTo(13, 5.5)
        outline.lineTo(13, 14.5)
        outline.lineTo(3, 14.5)
        outline.closeSubpath()
        outline.moveTo(9, 1.5)
        outline.lineTo(9, 5.5)
        outline.lineTo(13, 5.5)
    else:
        outline.moveTo(1.5, 13)
        outline.lineTo(1.5, 3)
        outline.lineTo(6, 3)
        outline.lineTo(8, 5)
        outline.lineTo(14, 5)
        outline.lineTo(14, 7 if expanded else 13)
        if not expanded:
            outline.closeSubpath()
        else:
            outline.moveTo(1.5, 13)
            outline.lineTo(4, 7)
            outline.lineTo(15, 7)
            outline.lineTo(12.5, 13)
            outline.closeSubpath()
    painter.drawPath(outline)
    if unsaved:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme_colors(dark_mode)["accent"]))
        painter.drawEllipse(QPointF(13, 3), 2.6, 2.6)


def paint_tree_disclosure(painter, rotation, dark_mode):
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate((TREE_DISCLOSURE_SIZE - 1) / 2, (TREE_ICON_SIZE - 1) / 2)
    painter.rotate(rotation)
    pen = QPen(tree_icon_color(dark_mode), 1.3)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPolyline(QPolygonF([QPointF(-2, -3), QPointF(1, 0), QPointF(-2, 3)]))
    painter.restore()


def paint_tree_guides(painter, depth, ancestor_continuations, last_child, *, folder, height, dark_mode, selected=False):
    """Shared branch geometry for widget rows and native-tree delegates."""
    if not depth:
        return
    parent_x = Dimensions.LIST_ITEM_BASE_INDENT + TREE_DISCLOSURE_SIZE / 2
    painter.setPen(QPen(tree_guide_color(dark_mode, selected), 1))
    middle = height / 2
    for level, continues in enumerate(ancestor_continuations[:depth - 1]):
        if continues:
            x = parent_x + level * TREE_INDENT
            painter.drawLine(QPointF(x, 0), QPointF(x, height))
    x = parent_x + (depth - 1) * TREE_INDENT
    painter.drawLine(QPointF(x, 0), QPointF(x, middle if last_child else height))
    target_left = Dimensions.LIST_ITEM_BASE_INDENT + depth * TREE_INDENT
    painter.drawLine(QPointF(x, middle), QPointF(target_left - 6, middle))


class ElidedNameLabel(QLabel):
    """Keep a long filename inside its row without widening the library."""

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        painter = QPainter(self)
        if getattr(self, "_tree_drag_source", False):
            painter.setOpacity(0.45)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.contentsRect().width())
        painter.drawText(self.contentsRect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class TreeIcon(QWidget):
    """Small file/folder outlines with an unsaved marker that stays in place."""

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.setFixedSize(TREE_ICON_SIZE, TREE_ICON_SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.kind = kind
        self.expanded = False
        self.unsaved = False
        self.dark_mode = True
        self.drag_source = False

    def set_dark_mode(self, dark_mode):
        self.dark_mode = dark_mode
        self.update()

    def set_expanded(self, expanded):
        self.expanded = expanded
        self.update()

    def set_unsaved(self, unsaved):
        self.unsaved = unsaved
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.drag_source:
            painter.setOpacity(0.45)
        paint_tree_icon(painter, self.kind, expanded=self.expanded,
                        unsaved=self.unsaved, dark_mode=self.dark_mode)


class GuidedTreeRow(QWidget):
    """Paint branch guides without intercepting list selection or drag events."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tree_enabled = False
        self._tree_depth = 0
        self._tree_last_child = True
        self._tree_ancestor_continuations = ()
        self._tree_selected = False
        self._tree_drop_target = False
        self._tree_drop_peer = False
        self._tree_drag_source = False
        self._dark_mode = True

    def set_tree_selected(self, selected):
        self._tree_selected = bool(selected)
        self.update()

    def set_tree_drop_target(self, highlighted):
        self._tree_drop_target = bool(highlighted)
        self.update()

    def set_tree_drop_peer(self, highlighted):
        self._tree_drop_peer = bool(highlighted)
        self.update()

    def set_tree_drag_source(self, dragged):
        """Mute source contents without altering selection or branch guides."""
        self._tree_drag_source = bool(dragged)
        for label in self.findChildren(ElidedNameLabel):
            label._tree_drag_source = self._tree_drag_source
            label.update()
        for icon in self.findChildren(TreeIcon):
            icon.drag_source = self._tree_drag_source
            icon.update()
        self.update()

    def set_tree_position(self, depth, *, ancestor_continuations=(), last_child=True):
        self._tree_enabled = True
        self._tree_depth = max(0, int(depth))
        self._tree_last_child = bool(last_child)
        self._tree_ancestor_continuations = tuple(ancestor_continuations)
        self.layout().setContentsMargins(Dimensions.LIST_ITEM_BASE_INDENT + self._tree_depth * TREE_INDENT, 0, 8, 0)
        self.layout().setSpacing(TREE_GAP)
        self._update_row_height()
        self.update()

    def _update_row_height(self):
        if self._tree_enabled:
            self.setFixedHeight(tree_row_height(self.fontMetrics()))

    def set_dark_mode(self, dark_mode):
        self._dark_mode = dark_mode
        for icon in self.findChildren(TreeIcon):
            icon.set_dark_mode(dark_mode)
        self.update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and getattr(self, "_tree_enabled", False):
            self._update_row_height()

    def paintEvent(self, event):
        option = QStyleOption()
        option.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, self)
        if self._tree_drag_source:
            surface = self.parentWidget() or self
            painter.fillRect(self.rect(), surface.palette().color(QPalette.ColorRole.Window))
        elif self._tree_drop_target:
            colors = theme_colors(self._dark_mode)
            painter.fillRect(self.rect(), QColor(colors["selection"]))
            painter.fillRect(0, 0, 2, self.height(), QColor(colors["accent"]))
        elif self._tree_drop_peer and not self._tree_selected:
            painter.fillRect(self.rect(), tree_drop_peer_color(self._dark_mode))
        if self._tree_enabled:
            paint_tree_guides(
                painter, self._tree_depth, self._tree_ancestor_continuations,
                self._tree_last_child, folder=hasattr(self, "disclosure_btn"),
                height=self.height(), dark_mode=self._dark_mode,
                selected=self._tree_selected or self._tree_drop_target or self._tree_drop_peer,
            )


class EmptyFolderRow(GuidedTreeRow):
    """A visible terminal branch for an expanded folder with no children."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QHBoxLayout(self)
        self.label = QLabel("Empty folder")
        font = self.label.font()
        font.setItalic(True)
        self.label.setFont(font)
        layout.addWidget(self.label, 1)
        self.set_tree_position(1)

    def sizeHint(self):
        return QSize(0, self.height())

    def set_dark_mode(self, dark_mode):
        super().set_dark_mode(dark_mode)
        self.label.setStyleSheet(f"color: {tree_muted_color(dark_mode).name()}; background: transparent;")
