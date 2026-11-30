"""Read-only, in-memory previews for images, SVG drawings, and PDF pages."""

from pathlib import PurePath

from PyQt6.QtCore import QByteArray, QBuffer, QEvent, QIODevice, QRectF, QSize, QSizeF, Qt, QTimer
from PyQt6.QtGui import QColor, QImage, QImageReader, QPainter, QPalette
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QSpinBox, QStackedWidget,
    QToolButton, QVBoxLayout, QWidget,
)

from ..styles import theme_colors

try:
    from PyQt6.QtPdf import QPdfDocument
except ImportError:  # Qt PDF is distributed separately from PyQt6 starting with Qt 6.12.
    QPdfDocument = None


# Limit decoded images and PDF render buffers; zooming does not allocate a full-size bitmap.
_MAX_IMAGE_EDGE = 4096
_MAX_IMAGE_PIXELS = 12_000_000
_MAX_CANVAS_EDGE = 16384


def _bounded_size(size, edge=_MAX_IMAGE_EDGE, pixels=_MAX_IMAGE_PIXELS):
    width, height = float(size.width()), float(size.height())
    if width <= 0 or height <= 0:
        return QSize()
    scale = min(1.0, edge / max(width, height), (pixels / (width * height)) ** 0.5)
    return QSize(max(1, int(width * scale)), max(1, int(height * scale)))


class _PreviewCanvas(QWidget):
    """Paint directly into the visible viewport rather than enlarging source bitmaps."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QImage()
        self.svg = None
        self.paper = False
        self.setAccessibleName("File preview")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), Qt.GlobalColor.white)
        if not self.paper:
            # A light checkerboard makes both black artwork and transparency legible.
            tile = 12
            rect = event.rect()
            for y in range((rect.top() // tile) * tile, rect.bottom() + 1, tile):
                for x in range((rect.left() // tile) * tile, rect.right() + 1, tile):
                    if (x // tile + y // tile) % 2:
                        painter.fillRect(x, y, tile, tile, QColor("#E8E8E8"))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        bounds = QRectF(self.rect())
        if self.svg is not None:
            self.svg.render(painter, bounds)
        elif not self.image.isNull():
            painter.drawImage(bounds, self.image)


class MediaPreview(QWidget):
    """Native visual preview with fit/zoom and PDF page navigation.

    ``set_content`` accepts the original file bytes (or SVG source text), never writes
    them to disk, and returns False if an explanatory error is displayed. Callers
    can use ``supports_file`` before routing an unsupported file to their own view.
    """

    def __init__(self, parent=None, *, dark_mode=True):
        super().__init__(parent)
        self._kind = None
        self._natural_size = QSizeF()
        self._fit = True
        self._zoom = 1.0
        self._pdf = None
        self._pdf_buffer = None
        self._pdf_render_key = None
        self._page_index = 0
        self._error = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.toolbar = QWidget(self)
        toolbar_layout = QHBoxLayout(self.toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(4)
        self.previous_button = self._button("‹", "Previous page", lambda: self.set_page(self._page_index - 1))
        self.page_number = QSpinBox()
        self.page_number.setMinimum(1)
        self.page_number.setAccessibleName("PDF page")
        self.page_number.setToolTip("Go to page")
        self.page_number.setKeyboardTracking(False)
        self.page_number.valueChanged.connect(lambda value: self.set_page(value - 1))
        self.page_count_label = QLabel()
        self.page_count_label.setProperty("class", "muted")
        self.next_button = self._button("›", "Next page", lambda: self.set_page(self._page_index + 1))
        self._page_controls = (self.previous_button, self.page_number, self.page_count_label, self.next_button)
        for widget in self._page_controls:
            toolbar_layout.addWidget(widget)
        toolbar_layout.addStretch()
        self.zoom_out_button = self._button("−", "Zoom out", lambda: self.zoom_by(1 / 1.25))
        self.zoom_label = QLabel("100%")
        self.zoom_label.setMinimumWidth(42)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_in_button = self._button("+", "Zoom in", lambda: self.zoom_by(1.25))
        self.fit_button = self._button("Fit", "Fit preview to pane", self.fit_to_view)
        self.fit_button.setCheckable(True)
        for widget in (self.zoom_out_button, self.zoom_label, self.zoom_in_button, self.fit_button):
            toolbar_layout.addWidget(widget)
        layout.addWidget(self.toolbar)

        self.stack = QStackedWidget(self)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setMargin(16)
        self.message.setProperty("class", "muted")
        self.stack.addWidget(self.message)
        self.scroll_area = QScrollArea()
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll_area.setWidgetResizable(False)
        self.scroll_area.viewport().installEventFilter(self)
        self.canvas = _PreviewCanvas()
        self.scroll_area.setWidget(self.canvas)
        self.stack.addWidget(self.scroll_area)
        layout.addWidget(self.stack, 1)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(40)
        self._resize_timer.timeout.connect(self._update_view)
        self.set_dark_mode(dark_mode)
        self.clear()

    @staticmethod
    def _button(text, description, callback):
        button = QToolButton()
        button.setText(text)
        button.setToolTip(description)
        button.setAccessibleName(description)
        button.clicked.connect(callback)
        return button

    @staticmethod
    def supports_file(name):
        suffix = PurePath(name).suffix.lower().lstrip(".")
        formats = {bytes(item).decode("ascii").lower() for item in QImageReader.supportedImageFormats()}
        return suffix in formats or suffix in {"pdf", "svg", "svgz"}

    @property
    def error_message(self):
        return self._error

    @property
    def page_count(self):
        return self._pdf.pageCount() if self._pdf is not None else 0

    @property
    def page_index(self):
        return self._page_index

    def clear(self):
        self._resize_timer.stop()
        if self._pdf is not None:
            self._pdf.close()
            self._pdf.deleteLater()
            self._pdf = None
        if self._pdf_buffer is not None:
            self._pdf_buffer.close()
            self._pdf_buffer.deleteLater()
            self._pdf_buffer = None
        if self.canvas.svg is not None:
            self.canvas.svg.deleteLater()
            self.canvas.svg = None
        self.canvas.image = QImage()
        self.canvas.paper = False
        self.canvas.update()
        self._kind = None
        self._natural_size = QSizeF()
        self._pdf_render_key = None
        self._page_index = 0
        self._fit = True
        self._zoom = 1.0
        self._error = ""
        self.toolbar.hide()
        for widget in self._page_controls:
            widget.hide()
        self.message.setText("Select an image or PDF to preview.")
        self.stack.setCurrentWidget(self.message)

    def _show_error(self, message):
        self.clear()
        self._error = message
        self.message.setText(message)
        return False

    def set_content(self, name, content):
        self.clear()
        if not self.supports_file(name):
            return self._show_error("A visual preview is not available for this file type.")
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        if not data:
            return self._show_error("This file is empty.")
        suffix = PurePath(name).suffix.lower()
        if suffix == ".pdf":
            if not self._load_pdf(data):
                return False
        elif suffix in {".svg", ".svgz"}:
            renderer = QSvgRenderer(self.canvas)
            renderer.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
            if not renderer.load(QByteArray(data)) or not renderer.isValid():
                renderer.deleteLater()
                return self._show_error("This SVG could not be displayed. The file may be damaged or unsupported.")
            if hasattr(renderer, "setAnimationEnabled"):
                renderer.setAnimationEnabled(False)
            self.canvas.svg = renderer
            self._natural_size = QSizeF(renderer.defaultSize())
            if self._natural_size.isEmpty():
                self._natural_size = renderer.viewBoxF().size()
            if self._natural_size.isEmpty():
                return self._show_error("This SVG has no visible dimensions.")
            self._kind = "svg"
        else:
            buffer = QBuffer()
            buffer.setData(QByteArray(data))
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buffer)
            reader.setAutoTransform(True)
            source_size = reader.size()
            if source_size.isValid():
                reader.setScaledSize(_bounded_size(source_size))
            image = reader.read()
            if image.isNull():
                return self._show_error("This image could not be displayed. The file may be damaged, too large, or unsupported.")
            # Some plugins do not honor scaledSize. Downsample before retaining the image.
            bounded = _bounded_size(image.size())
            if bounded != image.size():
                image = image.scaled(bounded, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.canvas.image = image
            self._natural_size = QSizeF(image.size())
            self._kind = "image"
        self.toolbar.show()
        for widget in self._page_controls:
            widget.setVisible(self._kind == "pdf")
        self.stack.setCurrentWidget(self.scroll_area)
        self.scroll_area.horizontalScrollBar().setValue(0)
        self.scroll_area.verticalScrollBar().setValue(0)
        self._update_view()
        return not self._error

    def _load_pdf(self, data):
        if QPdfDocument is None:
            return self._show_error("PDF preview is unavailable in this installation.")
        self._pdf_buffer = QBuffer(self)
        self._pdf_buffer.setData(QByteArray(data))
        self._pdf_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._pdf = QPdfDocument(self)
        self._pdf.load(self._pdf_buffer)
        if self._pdf.status() != QPdfDocument.Status.Ready or not self._pdf.pageCount():
            if self._pdf.error() in (
                QPdfDocument.Error.IncorrectPassword,
                QPdfDocument.Error.UnsupportedSecurityScheme,
            ):
                return self._show_error("This PDF is password protected. Unlock it before previewing.")
            return self._show_error("This PDF could not be displayed. The file may be damaged or unsupported.")
        self._kind = "pdf"
        self.canvas.paper = True
        self.page_number.blockSignals(True)
        self.page_number.setRange(1, self._pdf.pageCount())
        self.page_number.setValue(1)
        self.page_number.blockSignals(False)
        self.page_count_label.setText(f"of {self._pdf.pageCount()}")
        self._natural_size = self._pdf.pagePointSize(0)
        return True

    def set_page(self, index):
        if self._pdf is None or not 0 <= index < self.page_count:
            return
        self._page_index = index
        self.page_number.blockSignals(True)
        self.page_number.setValue(index + 1)
        self.page_number.blockSignals(False)
        self._natural_size = self._pdf.pagePointSize(index)
        self.scroll_area.horizontalScrollBar().setValue(0)
        self.scroll_area.verticalScrollBar().setValue(0)
        self._update_view()

    def fit_to_view(self):
        self._fit = True
        self._update_view()

    def zoom_by(self, factor):
        if self._kind is None:
            return
        self._fit = False
        self._zoom = min(8.0, max(0.05, self._zoom * factor))
        self._update_view()

    def _update_view(self):
        if self._kind is None or self._natural_size.isEmpty():
            return
        width, height = self._natural_size.width(), self._natural_size.height()
        if self._fit:
            # Use the full scroll-area bounds to avoid oscillating around scrollbar changes.
            available = self.scroll_area.contentsRect().size()
            self._zoom = min(max(1, available.width() - 24) / width,
                             max(1, available.height() - 24) / height)
        target = _bounded_size(QSizeF(width * self._zoom, height * self._zoom),
                               _MAX_CANVAS_EDGE, _MAX_CANVAS_EDGE ** 2)
        self.canvas.resize(target)
        self.fit_button.setChecked(self._fit)
        self.zoom_label.setText(f"{self._zoom:.0%}")
        self.zoom_out_button.setEnabled(self._zoom > 0.05)
        self.zoom_in_button.setEnabled(self._zoom < 8)
        if self._kind == "pdf":
            self.previous_button.setEnabled(self._page_index > 0)
            self.next_button.setEnabled(self._page_index + 1 < self.page_count)
            device_ratio = self.devicePixelRatioF()
            pixels = _bounded_size(QSizeF(target.width() * device_ratio, target.height() * device_ratio))
            key = (self._page_index, pixels.width(), pixels.height())
            if key != self._pdf_render_key:
                image = self._pdf.render(self._page_index, pixels)
                if image.isNull():
                    self._show_error("This PDF page could not be displayed.")
                    return
                self.canvas.image = image
                self._pdf_render_key = key
        self.canvas.update()

    def eventFilter(self, watched, event):
        if watched is self.scroll_area.viewport() and event.type() == QEvent.Type.Resize:
            self._resize_timer.start()
        return super().eventFilter(watched, event)

    def set_dark_mode(self, dark_mode):
        colors = theme_colors(dark_mode)
        background = colors["sidebar"]
        foreground = colors["text"]
        muted = colors["muted"]
        border = colors["accent"]
        hover = colors["field"]
        self.toolbar.setStyleSheet(f"""
            QToolButton {{
                color: {foreground}; background: transparent;
                border: 1px solid transparent; border-radius: 4px;
                padding: 3px 6px; min-width: 16px;
            }}
            QToolButton:hover, QToolButton:checked {{ background: {hover}; }}
            QToolButton:focus {{ border-color: {border}; }}
            QToolButton:disabled {{ color: {muted}; }}
            QLabel {{ color: {foreground}; }}
        """)
        palette = self.scroll_area.viewport().palette()
        palette.setColor(QPalette.ColorRole.Window, QColor(background))
        palette.setColor(QPalette.ColorRole.Base, QColor(background))
        self.scroll_area.viewport().setPalette(palette)
        self.scroll_area.viewport().setAutoFillBackground(True)
        self.canvas.update()
