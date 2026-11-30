"""Visual previews consume file bytes without writing or editing the source."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gzip
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QByteArray, QBuffer, QEvent, QIODevice, QSize, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPalette, QPdfWriter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject.ui.media_preview import MediaPreview, QPdfDocument, _bounded_size


APP = QApplication.instance() or QApplication([])
SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50"><rect width="50" height="50" fill="red"/></svg>'


def image_bytes(width=100, height=50):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise AssertionError("Failed to create image fixture")
    buffer.close()
    return bytes(data)


def pdf_bytes():
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setResolution(72)
    painter = QPainter(writer)
    painter.fillRect(0, 0, 100, 100, QColor("red"))
    writer.newPage()
    painter.fillRect(0, 0, 100, 100, QColor("blue"))
    painter.end()
    del writer
    buffer.close()
    return bytes(data)


class MediaPreviewTests(unittest.TestCase):
    def preview(self):
        preview = MediaPreview()
        preview.resize(640, 420)
        preview.show()
        APP.processEvents()

        def close():
            preview.clear()
            preview.close()
            preview.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(close)
        return preview

    def test_recognizes_visual_file_types_case_insensitively(self):
        for name in ("figure.PNG", "drawing.svg", "drawing.svgz", "document.PDF", "photo.jpg", "picture.webp"):
            with self.subTest(name=name):
                self.assertTrue(MediaPreview.supports_file(name))
        for name in ("main.py", "project.yaml", "LICENSE", "archive.zip"):
            with self.subTest(name=name):
                self.assertFalse(MediaPreview.supports_file(name))

    def test_raster_bytes_render_and_can_zoom_then_fit(self):
        preview = self.preview()
        content = image_bytes()
        self.assertTrue(preview.set_content("test.png", content))
        APP.processEvents()
        QTest.qWait(60)
        self.assertFalse(preview.canvas.image.isNull())
        self.assertEqual(preview.canvas.image.pixelColor(0, 0), QColor("red"))
        fit_width = preview.canvas.width()
        preview.zoom_out_button.click()
        self.assertLess(preview.canvas.width(), fit_width)
        self.assertFalse(preview.fit_button.isChecked())
        preview.fit_button.click()
        self.assertEqual(preview.canvas.width(), fit_width)
        self.assertTrue(preview.fit_button.isChecked())
        self.assertTrue(preview.page_number.isHidden())
        self.assertEqual(content, image_bytes())

    def test_svg_accepts_source_text_and_retains_vector_renderer(self):
        preview = self.preview()
        self.assertTrue(preview.set_content("drawing.svg", SVG))
        self.assertTrue(preview.canvas.svg.isValid())
        self.assertTrue(preview.canvas.image.isNull())
        self.assertEqual(preview._natural_size.width(), 100)
        self.assertEqual(preview._natural_size.height(), 50)
        self.assertIs(preview.stack.currentWidget(), preview.scroll_area)
        # Actual drawing contains both artwork and transparency, rather than XML text.
        rendered = preview.canvas.grab().toImage()
        self.assertEqual(rendered.pixelColor(rendered.width() // 4, rendered.height() // 2), QColor("red"))
        self.assertNotEqual(rendered.pixelColor(3 * rendered.width() // 4, rendered.height() // 2), QColor("red"))

    def test_failed_load_replaces_previous_image_with_plain_text_error(self):
        preview = self.preview()
        preview.set_content("good.png", image_bytes())
        for name, data in (("bad.png", b"not an image"), ("bad.svg", "<svg>"), ("empty.svg", ""), ("foo.zip", b"data")):
            with self.subTest(name=name):
                self.assertFalse(preview.set_content(name, data))
                self.assertTrue(preview.error_message)
                self.assertIs(preview.stack.currentWidget(), preview.message)
                self.assertEqual(preview.message.textFormat(), Qt.TextFormat.PlainText)
                self.assertTrue(preview.canvas.image.isNull())
                self.assertIsNone(preview.canvas.svg)
                self.assertTrue(preview.toolbar.isHidden())

    def test_compressed_svg_uses_vector_preview(self):
        preview = self.preview()
        self.assertTrue(preview.set_content("drawing.svgz", gzip.compress(SVG.encode("utf-8"))))
        self.assertTrue(preview.canvas.svg.isValid())

    def test_theme_changes_surrounding_canvas_without_recoloring_artwork(self):
        preview = self.preview()
        preview.set_content("drawing.svg", SVG)
        preview.set_dark_mode(False)
        self.assertEqual(preview.scroll_area.viewport().palette().color(QPalette.ColorRole.Base), QColor("#f4f4f3"))
        preview.set_dark_mode(True)
        self.assertEqual(preview.scroll_area.viewport().palette().color(QPalette.ColorRole.Base), QColor("#27282c"))
        self.assertTrue(preview.canvas.svg.isValid())

    def test_clear_releases_source_and_resets_view(self):
        preview = self.preview()
        preview.set_content("drawing.svg", SVG)
        preview.clear()
        self.assertIsNone(preview.canvas.svg)
        self.assertTrue(preview.canvas.image.isNull())
        self.assertEqual(preview.page_count, 0)
        self.assertEqual(preview.error_message, "")
        self.assertTrue(preview.toolbar.isHidden())
        self.assertIs(preview.stack.currentWidget(), preview.message)

    def test_resize_refits_without_exceeding_visible_area(self):
        preview = self.preview()
        preview.set_content("drawing.svg", SVG)
        preview.resize(300, 250)
        APP.processEvents()
        QTest.qWait(80)
        self.assertLess(preview.canvas.width(), preview.scroll_area.viewport().width())
        self.assertLess(preview.canvas.height(), preview.scroll_area.viewport().height())
        self.assertAlmostEqual(preview.canvas.width() / preview.canvas.height(), 2, delta=0.02)

    def test_large_raster_is_downsampled_before_retaining_preview(self):
        preview = self.preview()
        self.assertTrue(preview.set_content("wide.png", image_bytes(5000, 50)))
        self.assertLessEqual(preview.canvas.image.width(), 4096)
        self.assertAlmostEqual(preview.canvas.image.width() / preview.canvas.image.height(), 100, delta=3)

    def test_render_bounds_limit_both_edge_length_and_pixel_count(self):
        for source in (QSize(100000, 1000), QSize(10000, 10000), QSize(1, 100000)):
            with self.subTest(size=source):
                bounded = _bounded_size(source)
                self.assertLessEqual(max(bounded.width(), bounded.height()), 4096)
                self.assertLessEqual(bounded.width() * bounded.height(), 12_000_000)
                self.assertGreaterEqual(min(bounded.width(), bounded.height()), 1)

    def test_missing_optional_pdf_module_displays_fallback(self):
        preview = self.preview()
        with patch("makeproject.ui.media_preview.QPdfDocument", None):
            self.assertFalse(preview.set_content("document.pdf", b"%PDF-1.7"))
        self.assertIn("unavailable", preview.error_message)

    @unittest.skipIf(QPdfDocument is None, "PyQt6-Pdf not installed")
    def test_pdf_page_navigation_and_switching_to_image(self):
        preview = self.preview()
        content = pdf_bytes()
        self.assertTrue(preview.set_content("document.pdf", content), preview.error_message)
        self.assertEqual(preview.page_count, 2)
        self.assertEqual(preview.page_index, 0)
        self.assertFalse(preview.previous_button.isEnabled())
        self.assertTrue(preview.next_button.isEnabled())
        self.assertFalse(preview.canvas.image.isNull())
        first_page = preview.canvas.image.copy()
        preview.next_button.click()
        self.assertEqual(preview.page_index, 1)
        self.assertEqual(preview.page_number.value(), 2)
        self.assertFalse(preview.next_button.isEnabled())
        self.assertNotEqual(preview.canvas.image, first_page)
        preview.page_number.setValue(1)
        self.assertEqual(preview.page_index, 0)
        preview.set_page(99)
        self.assertEqual(preview.page_index, 0)
        self.assertTrue(preview.set_content("image.png", image_bytes()))
        self.assertIsNone(preview._pdf)
        self.assertIsNone(preview._pdf_buffer)
        self.assertFalse(preview.canvas.paper)

    @unittest.skipIf(QPdfDocument is None, "PyQt6-Pdf not installed")
    def test_invalid_pdf_is_recoverable(self):
        preview = self.preview()
        self.assertFalse(preview.set_content("broken.pdf", b"%PDF-bad"))
        self.assertIn("could not be displayed", preview.error_message)
        self.assertIsNone(preview._pdf)
        self.assertIsNone(preview._pdf_buffer)
        self.assertTrue(preview.set_content("good.pdf", pdf_bytes()))


if __name__ == "__main__":
    unittest.main()
