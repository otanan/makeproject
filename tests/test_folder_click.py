"""Real row hit targets must share the library's folder click handling."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QContextMenuEvent, QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject import library
from makeproject.ui.panels import FileTemplatesPanel, ProjectTemplatesPanel, ROLE_ITEM_PATH
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class FolderClickTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()

    def panel(self, cls):
        save = (
            library.save_file_template if cls is FileTemplatesPanel
            else library.save_project_template
        )
        save("outer/inner/child", "[]")
        panel = cls()
        panel.resize(640, 700)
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

    def row(self, panel, path="outer/inner"):
        for index in range(panel.template_list.count()):
            item = panel.template_list.item(index)
            if item.data(ROLE_ITEM_PATH) == path:
                return panel.template_list.itemWidget(item)
        self.fail(f"Missing folder {path!r}")

    def target_at(self, widget, pos=None):
        global_pos = widget.mapToGlobal(pos if pos is not None else widget.rect().center())
        target = APP.widgetAt(global_pos)
        self.assertIsNotNone(target)
        return target, target.mapFromGlobal(global_pos), global_pos

    def test_each_folder_hit_area_toggles_once_in_both_libraries(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            panel = self.panel(cls)
            clicks = []
            panel.template_list.itemClicked.connect(
                lambda item: clicks.append(item.data(ROLE_ITEM_PATH))
            )
            for area in ("disclosure_btn", "folder_icon", "name_label", "count_label", "blank", "guide"):
                with self.subTest(panel=cls.__name__, area=area):
                    row = self.row(panel)
                    before = row.is_expanded()
                    if area == "blank":
                        widget, pos = row, QPoint(row.width() - 2, row.height() // 2)
                    elif area == "guide":
                        widget, pos = row, QPoint(4, row.height() // 2)
                    else:
                        widget, pos = getattr(row, area), None
                    target, local_pos, _ = self.target_at(widget, pos)
                    clicks.clear()
                    QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=local_pos)
                    QTest.qWait(130)
                    self.assertEqual(clicks, ["outer/inner"])
                    self.assertEqual(self.row(panel).is_expanded(), not before)
                    self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), "outer/inner")

    def test_inline_folder_rename_keeps_mouse_and_keyboard_editing(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                panel._start_rename_folder("outer/inner")
                panel.refresh_list(immediate=True)
                QTest.qWait(80)
                row = self.row(panel)
                edit = row.name_edit
                self.assertIsNotNone(edit)
                target, local_pos, _ = self.target_at(edit)
                self.assertIs(target, edit)
                QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=local_pos)
                edit.selectAll()
                QTest.keyClicks(edit, "renamed")
                QTest.qWait(80)
                self.assertEqual(edit.text(), "renamed")
                self.assertTrue(row.is_expanded())
                QTest.keyClick(edit, Qt.Key.Key_Return)
                panel.refresh_list(immediate=True)
                APP.processEvents()
                self.assertTrue(self.row(panel, "outer/renamed").is_expanded())

    def test_double_click_can_still_start_folder_rename(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                target, local_pos, _ = self.target_at(self.row(panel).name_label)
                QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=local_pos)
                QTest.qWait(100)
                target, local_pos, _ = self.target_at(self.row(panel).name_label)
                QTest.mouseDClick(target, Qt.MouseButton.LeftButton, pos=local_pos)
                QTest.qWait(200)
                self.assertIsNotNone(self.row(panel).name_edit)

    def test_only_fast_double_clicks_rename_even_with_a_slow_system_setting(self):
        # Send Qt's double-click event explicitly: the OS can label a 350 ms
        # pair a double-click even though MakeProject should toggle twice.
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            for elapsed, system_interval, rename in (
                (0.249, 1000, True), (0.251, 1000, False),
                (0.350, 1000, False), (0.190, 180, False),
            ):
                with self.subTest(panel=cls.__name__, elapsed=elapsed, system_interval=system_interval):
                    panel = self.panel(cls)
                    before = self.row(panel).is_expanded()
                    with patch("makeproject.ui.panels.monotonic", side_effect=(10.0, 10.0 + elapsed)):
                        with patch.object(QApplication, "doubleClickInterval", return_value=system_interval):
                            target, position, _ = self.target_at(self.row(panel).name_label)
                            QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=position)
                            APP.processEvents()
                            self.assertEqual(self.row(panel).is_expanded(), not before)
                            target, position, _ = self.target_at(self.row(panel).name_label)
                            QTest.mouseDClick(target, Qt.MouseButton.LeftButton, pos=position)
                            QTest.mouseRelease(target, Qt.MouseButton.LeftButton, pos=position)
                            APP.processEvents()
                    panel.refresh_list(immediate=True)
                    self.assertEqual(self.row(panel).name_edit is not None, rename)
                    if not rename:
                        self.assertEqual(self.row(panel).is_expanded(), before)

    def test_fast_double_click_on_disclosure_or_guides_only_toggles(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            panel = self.panel(cls)
            for area in ("disclosure_btn", "guide", "count_label"):
                with self.subTest(panel=cls.__name__, area=area):
                    before = self.row(panel).is_expanded()
                    row = self.row(panel)
                    if area == "guide":
                        widget, position = row, QPoint(4, row.height() // 2)
                    else:
                        widget, position = getattr(row, area), None
                    target, position, _ = self.target_at(widget, position)
                    QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=position)
                    APP.processEvents()
                    QTest.mouseDClick(target, Qt.MouseButton.LeftButton, pos=position)
                    QTest.mouseRelease(target, Qt.MouseButton.LeftButton, pos=position)
                    APP.processEvents()
                    self.assertIsNone(self.row(panel).name_edit)
                    self.assertEqual(self.row(panel).is_expanded(), before)

    def test_slow_double_click_survives_inventory_refresh_or_removed_folder(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            for change in ("add", "remove"):
                with self.subTest(panel=cls.__name__, change=change):
                    panel = self.panel(cls)
                    target, position, global_position = self.target_at(self.row(panel).name_label)
                    event = QMouseEvent(
                        QEvent.Type.MouseButtonDblClick, QPointF(position), QPointF(global_position),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                    )
                    previous_item = panel._tree_items[("folder", "outer/inner")]
                    with patch("makeproject.ui.panels.monotonic", side_effect=(10.0, 10.35)):
                        QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=position)
                        self.assertEqual(panel._pending_click_name, "outer/inner")
                        if change == "add":
                            save = (library.save_file_template if cls is FileTemplatesPanel
                                    else library.save_project_template)
                            save("outer/new", "[]")
                        else:
                            delete = (library.delete_file_template_folder if cls is FileTemplatesPanel
                                      else library.delete_project_template_folder)
                            self.assertTrue(delete("outer/inner"))
                        # The pending first toggle rebuilds the list, destroying
                        # the item that the second event initially points to.
                        self.assertTrue(panel._handle_folder_double_click(event))
                    APP.processEvents()
                    if change == "add":
                        self.assertIsNot(panel._tree_items[("folder", "outer/inner")], previous_item)
                        self.assertTrue(self.row(panel).is_expanded())
                        self.assertIsNone(self.row(panel).name_edit)
                    else:
                        self.assertNotIn(("folder", "outer/inner"), panel._tree_items)
                        self.assertIsNone(panel._pending_click_name)

    def test_second_click_does_not_toggle_a_folder_hidden_by_the_first(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                target, position, global_position = self.target_at(self.row(panel).name_label)
                event = QMouseEvent(
                    QEvent.Type.MouseButtonDblClick, QPointF(position), QPointF(global_position),
                    Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                )
                panel._on_item_clicked(panel._tree_items[("folder", "outer")])
                self.assertTrue(panel._handle_folder_double_click(event))
                APP.processEvents()
                self.assertFalse(self.row(panel, "outer").is_expanded())
                self.assertTrue(panel._tree_items[("folder", "outer/inner")].isHidden())
                self.assertTrue(self.row(panel).is_expanded())
                self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), "outer")

    def test_different_folder_or_missing_first_click_cannot_start_rename(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            for first_folder in (None, "outer/inner"):
                with self.subTest(panel=cls.__name__, first_folder=first_folder):
                    panel = self.panel(cls)
                    if first_folder:
                        target, position, _ = self.target_at(self.row(panel, first_folder).name_label)
                        QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=position)
                        APP.processEvents()
                    target, position, _ = self.target_at(self.row(panel, "outer").name_label)
                    QTest.mouseDClick(target, Qt.MouseButton.LeftButton, pos=position)
                    QTest.mouseRelease(target, Qt.MouseButton.LeftButton, pos=position)
                    APP.processEvents()
                    self.assertIsNone(self.row(panel, "outer").name_edit)
                    self.assertFalse(self.row(panel, "outer").is_expanded())

    def test_drag_cancels_the_candidate_for_double_click_rename(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                target, position, _ = self.target_at(self.row(panel).name_label)
                QTest.mousePress(target, Qt.MouseButton.LeftButton, pos=position)
                moved = position + QPoint(QApplication.startDragDistance() + 1, 0)
                move = QMouseEvent(
                    QEvent.Type.MouseMove, QPointF(moved), QPointF(target.mapToGlobal(moved)),
                    Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                )
                with patch.object(panel, "_start_drag") as drag:
                    APP.sendEvent(target, move)
                    drag.assert_called_once()
                QTest.mouseRelease(target, Qt.MouseButton.LeftButton, pos=position)
                APP.processEvents()
                QTest.mouseDClick(target, Qt.MouseButton.LeftButton, pos=position)
                QTest.mouseRelease(target, Qt.MouseButton.LeftButton, pos=position)
                APP.processEvents()
                self.assertIsNone(self.row(panel).name_edit)

    def test_return_key_still_renames_folders_without_a_mouse_click(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                for index in range(panel.template_list.count()):
                    item = panel.template_list.item(index)
                    if item.data(ROLE_ITEM_PATH) == "outer/inner":
                        panel.template_list.setCurrentItem(item)
                        break
                QTest.keyClick(panel.template_list, Qt.Key.Key_Return)
                panel.refresh_list(immediate=True)
                self.assertIsNotNone(self.row(panel).name_edit)

    def test_file_double_click_rename_keeps_the_system_interval(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                name = "outer/inner/child"
                target, position, _ = self.target_at(self.row(panel, name).name_label)
                QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=position)
                APP.processEvents()
                QTest.mouseDClick(target, Qt.MouseButton.LeftButton, pos=position)
                QTest.mouseRelease(target, Qt.MouseButton.LeftButton, pos=position)
                panel.refresh_list(immediate=True)
                self.assertIsNotNone(self.row(panel, name).name_edit)

    def test_folder_refresh_focus_change_cannot_process_the_same_click_twice(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            for entry in ("_process_single_click_folder", "_finalize_pending_click"):
                with self.subTest(panel=cls.__name__, entry=entry):
                    panel = self.panel(cls)
                    panel._pending_click_name = "outer/inner"
                    panel._pending_click_type = "folder"
                    before = self.row(panel).is_expanded()
                    original_refresh = panel._toggle_tree_folder
                    reentered = False

                    def refresh_with_focus_out(*args, **kwargs):
                        nonlocal reentered
                        # Cocoa sends FocusOut synchronously when the focused
                        # row is destroyed during the list refresh.
                        if not reentered:
                            reentered = True
                            panel._finalize_pending_click()
                        return original_refresh(*args, **kwargs)

                    with patch.object(panel, "_toggle_tree_folder", side_effect=refresh_with_focus_out):
                        with patch.object(panel, "_on_folder_toggled", wraps=panel._on_folder_toggled) as toggle:
                            getattr(panel, entry)()
                            toggle.assert_called_once_with("outer/inner", not before)
                    self.assertTrue(reentered)
                    self.assertIsNone(panel._pending_click_name)
                    self.assertEqual(self.row(panel).is_expanded(), not before)

    def test_loading_template_focus_change_cannot_process_the_same_click_twice(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            for entry in ("_process_single_click", "_finalize_pending_click"):
                with self.subTest(panel=cls.__name__, entry=entry):
                    panel = self.panel(cls)
                    name = "outer/inner/child"
                    panel._pending_click_name = name
                    panel._pending_click_type = "template"
                    loaded = []

                    def load_with_focus_out(path):
                        loaded.append(path)
                        if len(loaded) == 1:
                            panel._finalize_pending_click()

                    if cls is FileTemplatesPanel:
                        with patch.object(panel, "_load_template", side_effect=load_with_focus_out):
                            getattr(panel, entry)()
                    else:
                        panel.template_selected.connect(load_with_focus_out)
                        try:
                            getattr(panel, entry)()
                        finally:
                            panel.template_selected.disconnect(load_with_focus_out)
                    self.assertEqual(loaded, [name])
                    self.assertIsNone(panel._pending_click_name)

    def test_context_menu_routes_from_folder_name_to_the_list(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                positions = []
                panel.template_list.customContextMenuRequested.disconnect()
                panel.template_list.customContextMenuRequested.connect(positions.append)
                target, local_pos, global_pos = self.target_at(self.row(panel).name_label)
                event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, local_pos, global_pos)
                APP.sendEvent(target, event)
                self.assertEqual(len(positions), 1)
                self.assertEqual(panel.template_list.itemAt(positions[0]).data(ROLE_ITEM_PATH), "outer/inner")
