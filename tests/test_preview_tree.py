"""The generated preview shares Guided tree geometry and native interactions."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from unittest.mock import patch

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject.constants import Dimensions
from makeproject.template_engine import FileNode
from makeproject.ui.panels import PreviewPanel
from makeproject.ui.preview_tree import ROLE_FILE_COUNT
from makeproject.ui.tree_rows import TREE_DISCLOSURE_SIZE, TREE_GAP, TREE_ICON_SIZE, TREE_INDENT, tree_guide_color, tree_row_height
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class PreviewTreeTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()
        self.panel = PreviewPanel()
        self.panel.resize(620, 680)
        self.panel.splitter.setSizes([460, 160])
        self.panel.show()
        self.panel.activateWindow()
        APP.setActiveWindow(self.panel)
        self.root = FileNode('', is_folder=True, children=[
            FileNode('assets', is_folder=True, children=[
                FileNode('empty', is_folder=True),
                FileNode('nested', is_folder=True, children=[FileNode('drawing.txt', content='drawing')]),
                FileNode('first.txt', content='first'),
                FileNode('last.txt', content='last'),
            ]),
            FileNode('README.md', content='readme'),
        ])
        self.panel.update_tree(self.root)
        APP.processEvents()
        self.addCleanup(self.close)

    def close(self):
        self.panel.close()
        self.panel.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def item(self, path):
        item = self.panel._find_item_by_path(path)
        self.assertIsNotNone(item)
        return item

    def test_row_geometry_counts_and_terminal_guides_match_shared_style(self):
        tree = self.panel.tree
        self.assertEqual(tree.indentation(), TREE_INDENT)
        self.assertEqual(tree.visualItemRect(self.item('assets')).height(), tree_row_height(tree.fontMetrics()))
        self.assertEqual(self.item('assets').data(0, ROLE_FILE_COUNT), 3)
        self.assertEqual(self.item('assets/nested').data(0, ROLE_FILE_COUNT), 1)
        self.assertEqual(self.item('assets/empty').data(0, ROLE_FILE_COUNT), 0)
        x = Dimensions.LIST_ITEM_BASE_INDENT + TREE_DISCLOSURE_SIZE // 2
        for dark in (False, True):
            with self.subTest(dark=dark):
                self.panel.set_dark_mode(dark)
                APP.processEvents()
                image = tree.viewport().grab().toImage()
                scale = image.devicePixelRatio()
                def color(px, py):
                    return image.pixelColor(round(px * scale), round(py * scale))
                first = tree.visualItemRect(self.item('assets/first.txt'))
                last = tree.visualItemRect(self.item('assets/last.txt'))
                nested = tree.visualItemRect(self.item('assets/nested/drawing.txt'))
                expected = tree_guide_color(dark)
                self.assertEqual(color(x, first.bottom() - 2), expected)
                self.assertEqual(color(x, last.top() + 2), expected)
                self.assertNotEqual(color(x, last.bottom() - 2), expected)
                # Ancestor guides must survive QTreeView's indentation clipping.
                self.assertEqual(color(x, nested.center().y()), expected)

    def test_folder_disclosure_icon_label_count_and_gutter_toggle_once(self):
        tree = self.panel.tree
        folder = self.item('assets/nested')
        depth = 1
        control_x = Dimensions.LIST_ITEM_BASE_INDENT + depth * TREE_INDENT
        targets = {
            'disclosure': control_x + 7,
            'icon': control_x + TREE_DISCLOSURE_SIZE + TREE_GAP + 7,
            'label': control_x + TREE_DISCLOSURE_SIZE + TREE_ICON_SIZE + 2 * TREE_GAP + 20,
            'count': tree.viewport().width() - 14,
            'guide': 4,
        }
        clicked = []
        tree.itemClicked.connect(lambda item, _column: clicked.append(item))
        for area, x in targets.items():
            with self.subTest(area=area):
                previous = folder.isExpanded()
                clicked.clear()
                point = QPoint(x, tree.visualItemRect(folder).center().y())
                QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
                APP.processEvents()
                self.assertEqual(folder.isExpanded(), not previous)
                self.assertEqual(clicked, [folder])
                self.assertIs(tree.currentItem(), folder)

    def test_empty_folder_child_is_visible_muted_and_skipped_by_keyboard(self):
        tree = self.panel.tree
        folder = self.item('assets/empty')
        empty = folder.child(0)
        self.assertEqual(empty.text(0), 'Empty folder')
        self.assertTrue(empty.font(0).italic())
        self.assertFalse(empty.flags() & Qt.ItemFlag.ItemIsSelectable)
        self.assertFalse(empty.flags() & Qt.ItemFlag.ItemIsEnabled)
        self.assertFalse(tree.visualItemRect(empty).isEmpty())
        tree.setCurrentItem(folder)
        QTest.keyClick(tree, Qt.Key.Key_Down, Qt.KeyboardModifier.KeypadModifier)
        self.assertIs(tree.currentItem(), self.item('assets/nested'))
        QTest.keyClick(tree, Qt.Key.Key_Up, Qt.KeyboardModifier.KeypadModifier)
        self.assertIs(tree.currentItem(), folder)
        QTest.keyClick(tree, Qt.Key.Key_Left, Qt.KeyboardModifier.KeypadModifier)
        self.assertFalse(folder.isExpanded())
        QTest.keyClick(tree, Qt.Key.Key_Right, Qt.KeyboardModifier.KeypadModifier)
        self.assertTrue(folder.isExpanded())

    def test_content_refresh_reuses_selected_item_and_keeps_collapsed_folders(self):
        tree = self.panel.tree
        folder = self.item('assets/nested')
        folder.setExpanded(False)
        selected = self.item('assets/last.txt')
        tree.setCurrentItem(selected)
        self.root.children[0].children[-1].content = 'updated last'
        self.panel.update_tree(self.root)
        self.assertIs(tree.currentItem(), selected)
        self.assertIs(self.item('assets/nested'), folder)
        self.assertFalse(folder.isExpanded())
        self.assertEqual(self.panel.content_view.toPlainText(), 'updated last')

    def test_file_selection_and_generate_context_menu_are_preserved(self):
        item = self.item('assets/last.txt')
        point = self.panel.tree.visualItemRect(item).center()
        QTest.mouseClick(self.panel.tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(self.panel.content_view.toPlainText(), 'last')
        generated = []
        self.panel.generate_item_requested.connect(generated.append)
        def choose(menu, _position):
            return menu.actions()[0]
        with patch('makeproject.ui.panels.QMenu.exec', choose):
            self.panel._show_context_menu(point)
        self.assertEqual(generated, ['assets/last.txt'])
