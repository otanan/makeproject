"""Drag feedback paints destinations without restyling controls or losing selection."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtGui import QColor, QFont, QPalette
from PyQt6.QtWidgets import QApplication, QListWidget, QListWidgetItem

from makeproject.constants import Dimensions
from makeproject.styles import load_qss, theme_colors
from makeproject.ui.template_items import FolderListItem, TemplateListItem
from makeproject.ui.tree_rows import (
    TREE_DISCLOSURE_SIZE,
    create_tree_drag_pixmap,
    tree_drop_peer_color,
    tree_guide_color,
)


APP = QApplication.instance() or QApplication([])


class DragPaintingTests(unittest.TestCase):
    def row(self, dark, folder=False):
        view = QListWidget()
        view.setStyleSheet(load_qss("dark" if dark else "light", 12))
        view.resize(420, 100)
        item = QListWidgetItem()
        view.addItem(item)
        row = FolderListItem("preamble") if folder else TemplateListItem("proposal.typ")
        row.set_tree_position(1, last_child=False)
        row.set_dark_mode(dark)
        item.setSizeHint(row.sizeHint())
        view.setItemWidget(item, row)
        view.show()
        APP.processEvents()
        view.clearSelection()
        row.set_tree_selected(False)

        def cleanup():
            view.close()
            view.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(cleanup)
        return view, item, row

    def pixel(self, view, row, point):
        APP.processEvents()
        mapped = row.mapTo(view.viewport(), point)
        image = view.viewport().grab().toImage()
        ratio = image.devicePixelRatio()
        return image.pixelColor(round(mapped.x() * ratio), round(mapped.y() * ratio))

    def test_shared_peer_tint_and_header_accent_are_painted_without_stylesheets(self):
        guide_x = Dimensions.LIST_ITEM_BASE_INDENT + TREE_DISCLOSURE_SIZE // 2
        for dark in (False, True):
            for folder in (False, True):
                with self.subTest(dark=dark, folder=folder):
                    view, item, row = self.row(dark, folder)
                    original_sheet = row.styleSheet()
                    if folder:
                        row.set_tree_drop_target(True)
                    else:
                        row.set_tree_drop_peer(True)
                    background = QColor(theme_colors(dark)["selection"]) if folder else tree_drop_peer_color(dark)
                    self.assertEqual(self.pixel(view, row, QPoint(300, 4)), background)
                    self.assertEqual(self.pixel(view, row, QPoint(guide_x, 4)), tree_guide_color(dark, True))
                    if folder:
                        self.assertEqual(self.pixel(view, row, QPoint(0, 4)), QColor(theme_colors(dark)["accent"]))
                    self.assertEqual(row.styleSheet(), original_sheet)
                    self.assertFalse(item.isSelected())
                    row.set_tree_drop_target(False)
                    row.set_tree_drop_peer(False)
                    self.assertEqual(self.pixel(view, row, QPoint(guide_x, 4)), tree_guide_color(dark))

    def test_selected_peer_keeps_active_selection_while_drag_feedback_clears(self):
        for dark in (False, True):
            view, item, row = self.row(dark)
            item.setSelected(True)
            row.set_tree_selected(True)
            for highlighted in (True, False):
                row.set_tree_drop_peer(highlighted)
                self.assertEqual(self.pixel(view, row, QPoint(300, 4)), QColor(theme_colors(dark)["selection"]))
                self.assertTrue(item.isSelected())

    def test_drag_source_mutes_contents_and_restores_selected_appearance(self):
        guide_x = Dimensions.LIST_ITEM_BASE_INDENT + TREE_DISCLOSURE_SIZE // 2
        for dark in (False, True):
            view, item, row = self.row(dark)
            item.setSelected(True)
            row.set_tree_selected(True)
            APP.processEvents()
            before = row.grab().toImage()
            row.set_tree_drag_source(True)
            self.assertTrue(item.isSelected())
            self.assertEqual(self.pixel(view, row, QPoint(300, 4)), view.viewport().palette().color(QPalette.ColorRole.Window))
            self.assertEqual(self.pixel(view, row, QPoint(guide_x, 4)), tree_guide_color(dark, True))
            self.assertTrue(row.name_label._tree_drag_source)
            self.assertTrue(row.file_icon.drag_source)
            self.assertNotEqual(row.grab().toImage(), before)
            row.set_tree_drag_source(False)
            APP.processEvents()
            self.assertEqual(row.grab().toImage(), before)
            self.assertFalse(row.name_label._tree_drag_source)
            self.assertFalse(row.file_icon.drag_source)

    def test_drag_label_is_neutral_bounded_and_retina_aware(self):
        for dark in (False, True):
            for kind in ("file", "folder"):
                normal = create_tree_drag_pixmap("proposal.typ", kind, dark, QFont("Helvetica", 12))
                retina = create_tree_drag_pixmap("proposal.typ", kind, dark, QFont("Helvetica", 12), 2)
                self.assertEqual(retina.devicePixelRatio(), 2)
                self.assertEqual(retina.width(), normal.width() * 2)
                self.assertEqual(retina.height(), normal.height() * 2)
                self.assertLess(normal.height(), 40)
                image = normal.toImage()
                self.assertEqual(image.pixelColor(normal.width() // 2, 1), QColor(theme_colors(dark)["sidebar"]))
                self.assertLess(image.pixelColor(0, 0).alpha(), 32)
                self.assertGreater(image.pixelColor(normal.width() // 2, normal.height() // 2).alpha(), 0)
                long = create_tree_drag_pixmap("very-long-" * 100 + ".typ", kind, dark, QFont("Helvetica", 12))
                self.assertLessEqual(long.width(), 272)


if __name__ == "__main__":
    unittest.main()
