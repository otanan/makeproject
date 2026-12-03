"""Guided hierarchy keeps file ownership clear through library interactions."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject import library
from makeproject.constants import Dimensions
from makeproject.styles import load_qss, theme_colors
from makeproject.ui.panels import (
    FileTemplatesPanel,
    ProjectTemplatesPanel,
    ROLE_ITEM_PATH,
    ROLE_ITEM_TYPE,
    ROLE_TREE_ANCESTOR_CONTINUATIONS,
    ROLE_TREE_DEPTH,
    ROLE_TREE_LAST_CHILD,
)
from makeproject.ui.template_items import FolderListItem, TemplateListItem
from makeproject.ui.tree_rows import (
    TREE_DISCLOSURE_SIZE, TREE_GAP, TREE_INDENT, tree_drop_peer_color, tree_guide_color,
)
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class GuidedTreeTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()

    def panel(self, cls=FileTemplatesPanel):
        panel = cls()
        panel.resize(960, 700)
        panel.show()
        panel.activateWindow()
        panel.refresh_list(immediate=True)
        APP.processEvents()

        def close():
            panel._refresh_timer.stop()
            panel._search_timer.stop()
            panel._click_timer.stop()
            panel.close()
            panel.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(close)
        return panel

    def item(self, panel, path):
        for index in range(panel.template_list.count()):
            item = panel.template_list.item(index)
            if item.data(ROLE_ITEM_PATH) == path:
                return item
        self.fail(f"Missing tree entry {path!r}")

    def paths(self, panel):
        return [
            panel.template_list.item(index).data(ROLE_ITEM_PATH)
            for index in range(panel.template_list.count())
            if panel.template_list.item(index).data(ROLE_ITEM_TYPE) not in ("add_button", "empty")
            and not panel.template_list.item(index).isHidden()
        ]

    def widget(self, panel, path):
        return panel.template_list.itemWidget(self.item(panel, path))

    def text_x(self, panel, path):
        widget = self.widget(panel, path)
        label = widget.name_label if widget.name_label is not None else widget.name_edit
        return label.mapTo(panel.template_list.viewport(), QPoint(0, 0)).x()

    def refresh(self, panel):
        panel.refresh_list(immediate=True)
        APP.processEvents()

    def guide_sample(self, panel, path):
        """Sample the actual viewport, including Qt's selection background."""
        item = self.item(panel, path)
        widget = panel.template_list.itemWidget(item)
        depth = item.data(ROLE_TREE_DEPTH)
        x = Dimensions.LIST_ITEM_BASE_INDENT + TREE_DISCLOSURE_SIZE // 2 + (depth - 1) * TREE_INDENT
        point = widget.mapTo(panel.template_list.viewport(), QPoint(x, widget.height() // 4))
        image = panel.template_list.viewport().grab().toImage()
        scale = image.devicePixelRatio()
        guide = image.pixelColor(round(point.x() * scale), round(point.y() * scale))
        background = image.pixelColor(round((point.x() + 5) * scale), round(point.y() * scale))
        return guide, background

    @staticmethod
    def contrast_ratio(first, second):
        def luminance(color):
            channels = [value / 255 for value in (color.red(), color.green(), color.blue())]
            channels = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
                        for value in channels]
            return sum(value * weight for value, weight in zip(channels, (0.2126, 0.7152, 0.0722)))
        light, dark = sorted((luminance(first), luminance(second)), reverse=True)
        return (light + 0.05) / (dark + 0.05)

    def test_selected_folder_and_file_guides_stay_visible_in_both_libraries_and_themes(self):
        for save, cls in (
            (library.save_file_template, FileTemplatesPanel),
            (library.save_project_template, ProjectTemplatesPanel),
        ):
            save("outer/inner/a", "[]")
            save("outer/z", "[]")
            panel = self.panel(cls)
            if isinstance(panel, ProjectTemplatesPanel):
                # The main window normally acknowledges a loaded project.
                panel.template_selected.connect(panel.set_current_template)
            for dark in (False, True):
                panel.setStyleSheet(load_qss("dark" if dark else "light"))
                panel.set_dark_mode(dark)
                for path in ("outer/inner", "outer/inner/a"):
                    with self.subTest(panel=cls.__name__, dark=dark, path=path):
                        panel.template_list.setCurrentItem(self.item(panel, path))
                        APP.processEvents()
                        self.assertTrue(self.item(panel, path).isSelected())
                        guide, background = self.guide_sample(panel, path)
                        self.assertEqual(guide, tree_guide_color(dark, selected=True))
                        self.assertEqual(background, QColor(theme_colors(dark)["selection"]))
                        self.assertGreaterEqual(self.contrast_ratio(guide, background), 3)

                        # Refresh recreates row widgets; retained selection must
                        # still be reflected in their guide colors.
                        self.refresh(panel)
                        self.assertTrue(self.item(panel, path).isSelected())
                        self.assertEqual(self.guide_sample(panel, path)[0], tree_guide_color(dark, selected=True))
                        panel.template_list.clearSelection()
                        APP.processEvents()
                        self.assertEqual(self.guide_sample(panel, path)[0], tree_guide_color(dark))

    def test_shared_drop_tint_keeps_guides_legible_and_restores_selection_color(self):
        for save, cls in (
            (library.save_file_template, FileTemplatesPanel),
            (library.save_project_template, ProjectTemplatesPanel),
        ):
            save("outer/inner/a", "[]")
            save("outer/z", "[]")
            panel = self.panel(cls)
            panel._drag_source_name = "drag-source"
            panel._drag_source_kind = "template"
            for dark in (False, True):
                panel.setStyleSheet(load_qss("dark" if dark else "light"))
                panel.set_dark_mode(dark)
                for path in ("outer/inner", "outer/inner/a"):
                    with self.subTest(panel=cls.__name__, dark=dark, path=path):
                        panel.template_list.clearSelection()
                        item = self.item(panel, path)
                        panel._update_drag_hover(item)
                        APP.processEvents()
                        guide, background = self.guide_sample(panel, path)
                        self.assertEqual(guide, tree_guide_color(dark, selected=True))
                        expected = (QColor(theme_colors(dark)["selection"])
                                    if item.data(ROLE_ITEM_TYPE) == "folder" else tree_drop_peer_color(dark))
                        self.assertEqual(background, expected)
                        self.assertGreaterEqual(self.contrast_ratio(guide, background), 3)
                        panel._clear_drag_hover()
                        APP.processEvents()
                        self.assertEqual(self.guide_sample(panel, path)[0], tree_guide_color(dark))

                        # Removing a drop highlight must not hide a guide on a
                        # row that remains selected underneath it.
                        item.setSelected(True)
                        panel._update_drag_hover(item)
                        panel._clear_drag_hover()
                        APP.processEvents()
                        self.assertEqual(self.guide_sample(panel, path)[0], tree_guide_color(dark, selected=True))

    def test_children_remain_indented_without_unused_disclosure_slots_in_both_libraries(self):
        for save, cls in (
            (library.save_file_template, FileTemplatesPanel),
            (library.save_project_template, ProjectTemplatesPanel),
        ):
            with self.subTest(panel=cls.__name__):
                save("preamble/child", "[]")
                save("root", "[]")
                panel = self.panel(cls)
                folder_x = self.text_x(panel, "preamble")
                self.assertEqual(self.text_x(panel, "root") + TREE_DISCLOSURE_SIZE + TREE_GAP, folder_x)
                self.assertGreater(self.text_x(panel, "preamble/child"), folder_x)
                self.assertEqual(self.text_x(panel, "preamble/child") - self.text_x(panel, "root"), TREE_INDENT)

    def test_nested_folder_rows_keep_ancestors_and_guide_continuations(self):
        library.save_file_template("outer/inner/a.txt", "A")
        library.save_file_template("outer/z.txt", "Z")
        library.save_file_template("root.txt", "root")
        panel = self.panel()
        self.assertEqual(self.paths(panel), ["outer", "outer/inner", "outer/inner/a.txt", "outer/z.txt", "root.txt"])
        self.assertEqual(self.item(panel, "outer/inner/a.txt").data(ROLE_TREE_DEPTH), 2)
        self.assertFalse(self.item(panel, "outer/inner").data(ROLE_TREE_LAST_CHILD))
        self.assertEqual(tuple(self.item(panel, "outer/inner/a.txt").data(ROLE_TREE_ANCESTOR_CONTINUATIONS)), (True,))
        self.assertTrue(self.item(panel, "outer/z.txt").data(ROLE_TREE_LAST_CHILD))
        self.assertGreater(self.text_x(panel, "outer/inner/a.txt"), self.text_x(panel, "outer/inner"))
        self.assertEqual(self.text_x(panel, "outer/inner"), self.text_x(panel, "outer/z.txt") + TREE_DISCLOSURE_SIZE + TREE_GAP)
        self.assertEqual(self.item(panel, "root.txt").data(ROLE_TREE_DEPTH), 0)

    def test_filter_recomputes_terminal_guide_without_changing_collapse_preference(self):
        library.save_file_template("preamble/alpha.sty", "A")
        library.save_file_template("preamble/zeta.sty", "Z")
        panel = self.panel()
        self.assertFalse(self.item(panel, "preamble/alpha.sty").data(ROLE_TREE_LAST_CHILD))
        panel._folder_expanded["preamble"] = False
        panel._search_filter = "alpha"
        self.refresh(panel)
        self.assertEqual(self.paths(panel), ["preamble", "preamble/alpha.sty"])
        self.assertTrue(self.item(panel, "preamble/alpha.sty").data(ROLE_TREE_LAST_CHILD))
        self.assertTrue(self.widget(panel, "preamble").is_expanded())
        self.assertFalse(panel._folder_expanded["preamble"])
        panel._search_filter = ""
        self.refresh(panel)
        self.assertEqual(self.paths(panel), ["preamble"])
        self.assertFalse(self.widget(panel, "preamble").is_expanded())

    def test_inline_new_row_extends_last_child_guide_and_uses_same_name_column(self):
        library.save_file_template("preamble/base.sty", "A")
        panel = self.panel()
        panel._create_new_template(folder="preamble")
        self.refresh(panel)
        self.assertEqual(self.paths(panel), ["preamble", "preamble/base.sty", ""])
        self.assertFalse(self.item(panel, "preamble/base.sty").data(ROLE_TREE_LAST_CHILD))
        self.assertTrue(self.item(panel, "").data(ROLE_TREE_LAST_CHILD))
        self.assertEqual(self.item(panel, "").data(ROLE_TREE_DEPTH), 1)
        self.assertEqual(self.text_x(panel, ""), self.text_x(panel, "preamble/base.sty"))
        panel._on_new_name_canceled("")
        self.refresh(panel)
        self.assertTrue(self.item(panel, "preamble/base.sty").data(ROLE_TREE_LAST_CHILD))

    def test_inline_rename_keeps_the_existing_hierarchy_column(self):
        for save, cls in (
            (library.save_file_template, FileTemplatesPanel),
            (library.save_project_template, ProjectTemplatesPanel),
        ):
            with self.subTest(panel=cls.__name__):
                save("outer/inner/template", "[]")
                panel = self.panel(cls)
                old_x = self.text_x(panel, "outer/inner/template")
                panel._start_rename_template("outer/inner/template")
                self.refresh(panel)
                self.assertIsNotNone(self.widget(panel, "outer/inner/template").name_edit)
                self.assertEqual(self.text_x(panel, "outer/inner/template"), old_x)
                self.assertEqual(self.item(panel, "outer/inner/template").data(ROLE_TREE_DEPTH), 2)

    def test_dirty_indicator_does_not_move_selected_filename(self):
        library.save_file_template("preamble/base.sty", "saved")
        panel = self.panel()
        panel._load_template("preamble/base.sty")
        self.refresh(panel)
        item = self.item(panel, "preamble/base.sty")
        label_x = self.text_x(panel, "preamble/base.sty")
        with patch.object(panel, "refresh_list") as refresh:
            panel.editor.insertPlainText("modified")
            refresh.assert_not_called()
        APP.processEvents()
        self.assertIs(panel.template_list.currentItem(), item)
        self.assertTrue(panel.template_list.itemWidget(item)._has_unsaved)
        self.assertEqual(self.text_x(panel, "preamble/base.sty"), label_x)

    def test_nested_folder_collapse_keeps_siblings_and_selection(self):
        library.save_file_template("outer/inner/a.txt", "A")
        library.save_file_template("outer/z.txt", "Z")
        panel = self.panel()
        panel._on_folder_toggled("outer/inner", False)
        APP.processEvents()
        self.assertEqual(self.paths(panel), ["outer", "outer/inner", "outer/z.txt"])
        self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), "outer/inner")
        self.assertFalse(self.item(panel, "outer/inner").data(ROLE_TREE_LAST_CHILD))
        self.assertTrue(self.item(panel, "outer/z.txt").data(ROLE_TREE_LAST_CHILD))
        panel._on_folder_toggled("outer/inner", True)
        APP.processEvents()
        self.assertIn("outer/inner/a.txt", self.paths(panel))

    def test_nested_empty_folder_stays_visible_after_its_last_file_moves(self):
        for save, create, cls in (
            (library.save_file_template, library.create_file_template_folder, FileTemplatesPanel),
            (library.save_project_template, library.create_project_template_folder, ProjectTemplatesPanel),
        ):
            with self.subTest(panel=cls.__name__):
                create("outer/empty")
                save("outer/inner/a", "[]")
                panel = self.panel(cls)
                self.assertIn("outer/empty", self.paths(panel))
                self.assertTrue(panel._move_template("outer/inner/a", None))
                APP.processEvents()
                self.assertIn("outer/inner", self.paths(panel))
                self.assertIn("a", self.paths(panel))
                self.assertEqual(self.item(panel, "outer/inner").data(ROLE_TREE_DEPTH), 1)

    def test_nested_folder_rename_stays_under_its_parent_and_preserves_draft(self):
        library.save_file_template("outer/inner/a.txt", "saved")
        panel = self.panel()
        panel._load_template("outer/inner/a.txt")
        panel.editor.setPlainText("unsaved")
        panel._drafts["outer/inner/a.txt"] = "unsaved"
        panel._on_folder_rename_confirmed("outer/inner", "renamed")
        self.refresh(panel)
        self.assertIn("outer/renamed", self.paths(panel))
        self.assertNotIn("renamed", self.paths(panel))
        self.assertEqual(panel._current_template, "outer/renamed/a.txt")
        self.assertEqual(panel.editor.toPlainText(), "unsaved")
        self.assertEqual(panel._drafts["outer/renamed/a.txt"], "unsaved")

    def test_count_labels_count_all_descendant_files_when_filtered_or_collapsed(self):
        library.save_file_template("outer/inner/a.txt", "A")
        library.save_file_template("outer/z.txt", "Z")
        panel = self.panel()
        self.assertEqual(self.widget(panel, "outer").count_label.text(), "2")
        self.assertEqual(self.widget(panel, "outer/inner").count_label.text(), "1")
        panel._search_filter = "a.txt"
        self.refresh(panel)
        self.assertEqual(self.widget(panel, "outer").count_label.text(), "2")
        panel._search_filter = ""
        panel._on_folder_toggled("outer", False)
        self.assertEqual(self.widget(panel, "outer").count_label.text(), "2")

    def test_macos_left_right_keys_navigate_parent_and_child_rows(self):
        library.save_file_template("outer/inner/a.txt", "A")
        panel = self.panel()
        panel._select_item_by_path("outer")
        panel.template_list.setFocus()
        modifier = Qt.KeyboardModifier.KeypadModifier
        QTest.keyClick(panel.template_list, Qt.Key.Key_Left, modifier)
        self.assertEqual(self.paths(panel), ["outer"])
        QTest.keyClick(panel.template_list, Qt.Key.Key_Right, modifier)
        self.assertIn("outer/inner/a.txt", self.paths(panel))
        self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), "outer")
        QTest.keyClick(panel.template_list, Qt.Key.Key_Right, modifier)
        self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), "outer/inner")
        QTest.keyClick(panel.template_list, Qt.Key.Key_Right, modifier)
        self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), "outer/inner/a.txt")
        QTest.keyClick(panel.template_list, Qt.Key.Key_Left, modifier)
        self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), "outer/inner")

    def test_rendered_guide_ends_at_last_child_midpoint_in_both_themes(self):
        folder = FolderListItem("preamble")
        child = TemplateListItem("base.sty")
        for widget in (folder, child):
            widget.resize(320, 30)
            widget.show()
            self.addCleanup(widget.deleteLater)
        folder.set_tree_position(0)
        APP.processEvents()
        guide_x = folder.disclosure_btn.mapTo(folder, QPoint(folder.disclosure_btn.width() // 2, 0)).x()

        def has_guide(image, y):
            scale = image.devicePixelRatio()
            background = image.pixelColor(round((guide_x - 5) * scale), round(y * scale))
            return any(image.pixelColor(round(x * scale), round(y * scale)) != background
                       for x in (guide_x - 1, guide_x, guide_x + 1))

        for dark in (False, True):
            with self.subTest(dark=dark):
                child.set_dark_mode(dark)
                child.set_tree_position(1, last_child=False)
                continuing = child.grab().toImage()
                top, bottom = child.height() // 4, child.height() * 3 // 4
                self.assertTrue(has_guide(continuing, top))
                self.assertTrue(has_guide(continuing, bottom))
                child.set_tree_position(1, last_child=True)
                terminal = child.grab().toImage()
                self.assertTrue(has_guide(terminal, top))
                self.assertFalse(has_guide(terminal, bottom))
