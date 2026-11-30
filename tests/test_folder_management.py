"""Folder creation and dragging work through both library panels."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PyQt6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt
from PyQt6.QtGui import QDropEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject import library
from makeproject.ui.panels import FileTemplatesPanel, ProjectTemplatesPanel, ROLE_ITEM_PATH
from makeproject.ui.window import MakeProjectWindow
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class FolderManagementTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()

    def libraries(self):
        return (
            (FileTemplatesPanel, self.files, library.save_file_template,
             library.create_file_template_folder, library.list_file_template_names),
            (ProjectTemplatesPanel, self.projects, library.save_project_template,
             library.create_project_template_folder, library.list_project_templates),
        )

    def panel(self, cls):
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

    def item(self, panel, path):
        for index in range(panel.template_list.count()):
            item = panel.template_list.item(index)
            if item.data(ROLE_ITEM_PATH) == path:
                return item
        self.fail(f"Missing folder {path!r}")

    def drop(self, panel, source, target=None):
        data = QMimeData()
        data.setData(panel._template_mime, source.encode())
        data.setData(panel._template_mime + "-kind", b"folder")
        point = (
            QPointF(panel.template_list.visualItemRect(self.item(panel, target)).center())
            if target else QPointF(10, panel.template_list.viewport().height() - 4)
        )
        event = QDropEvent(point, Qt.DropAction.MoveAction, data,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        panel._handle_drop(event)
        return event.isAccepted()

    def create_from_menu(self, panel, target=None):
        point = (
            panel.template_list.visualItemRect(self.item(panel, target)).center()
            if target else QPoint(10, panel.template_list.viewport().height() - 4)
        )

        def choose_new_folder(menu, _point):
            return next(action for action in menu.actions() if action.text() == "New Folder")

        with patch("makeproject.ui.panels.QMenu.exec", choose_new_folder):
            panel._show_context_menu(point)
        APP.processEvents()

    def test_folder_context_menu_creates_and_renames_a_nested_folder(self):
        for cls, base, save, _, _ in self.libraries():
            with self.subTest(panel=cls.__name__):
                save("outer/inner/child", "[]")
                panel = self.panel(cls)
                panel._folder_expanded["outer/inner"] = False
                panel.refresh_list(immediate=True)
                self.create_from_menu(panel, "outer/inner")
                self.assertTrue((base / "outer/inner/New Folder").is_dir())
                self.assertTrue(panel._folder_expanded["outer"])
                self.assertTrue(panel._folder_expanded["outer/inner"])
                self.assertEqual(panel._renaming_folder, "outer/inner/New Folder")
                row = panel.template_list.itemWidget(self.item(panel, "outer/inner/New Folder"))
                row.name_edit.setText("created")
                row._confirm_or_cancel()
                panel.refresh_list(immediate=True)
                APP.processEvents()
                self.assertTrue((base / "outer/inner/created").is_dir())
                self.assertFalse((base / "created").exists())
                self.assertIsNone(panel.template_list.itemWidget(self.item(panel, "outer/inner/created")).name_edit)

    def test_root_context_menu_skips_file_and_folder_name_collisions(self):
        for cls, base, _, create, _ in self.libraries():
            with self.subTest(panel=cls.__name__):
                (base / "New Folder").write_text("keep this file")
                create("New Folder (2)")
                panel = self.panel(cls)
                self.create_from_menu(panel)
                self.assertEqual(panel._renaming_folder, "New Folder (3)")
                self.assertTrue((base / "New Folder (3)").is_dir())
                self.assertEqual((base / "New Folder").read_text(), "keep this file")

    def test_folder_drop_remaps_drafts_current_template_and_expansion_states(self):
        for cls, base, save, create, names in self.libraries():
            with self.subTest(panel=cls.__name__):
                save("outer/source/nested/current", "- saved.txt")
                save("outer/source/other", "- other.txt")
                create("destination/inner")
                panel = self.panel(cls)
                old_current = "outer/source/nested/current"
                draft = "- unsaved.txt"
                if cls is FileTemplatesPanel:
                    panel._load_template(old_current)
                    panel.editor.setPlainText(draft)
                    drafts = panel._drafts
                else:
                    panel.set_current_template(old_current, "- saved.txt")
                    panel.mark_unsaved_changes(draft)
                    drafts = panel._draft_store
                drafts[old_current] = draft
                drafts["outer/source/other"] = "- other-draft.txt"
                renamed = []
                if cls is ProjectTemplatesPanel:
                    panel.template_renamed.connect(lambda old, new: renamed.append((old, new)))
                panel._folder_expanded.update({
                    "outer": True, "outer/source": False, "outer/source/nested": False,
                    "destination": True, "destination/inner": False,
                })
                panel.refresh_list(immediate=True)
                APP.processEvents()
                self.assertTrue(self.drop(panel, "outer/source", "destination/inner"))
                new_current = "destination/inner/source/nested/current"
                self.assertEqual(panel._current_template, new_current)
                self.assertEqual(drafts, {
                    new_current: draft,
                    "destination/inner/source/other": "- other-draft.txt",
                })
                self.assertFalse(panel._folder_expanded["destination/inner/source"])
                self.assertFalse(panel._folder_expanded["destination/inner/source/nested"])
                self.assertNotIn("outer/source", panel._folder_expanded)
                self.assertTrue(panel._folder_expanded["destination/inner"])
                self.assertTrue(panel._has_unsaved_changes)
                self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), "destination/inner/source")
                if cls is FileTemplatesPanel:
                    self.assertEqual(panel.editor.toPlainText(), draft)
                    self.assertEqual(panel.editor._filename, new_current)
                    self.assertIn(new_current, panel.reference_label.text())
                else:
                    self.assertEqual(set(renamed), {
                        (old_current, new_current),
                        ("outer/source/other", "destination/inner/source/other"),
                    })
                self.assertIn(new_current, names())
                self.assertTrue((base / "outer").is_dir())
                self.assertTrue(self.drop(panel, "destination/inner/source"))
                self.assertEqual(panel._current_template, "source/nested/current")
                self.assertIn("source/nested/current", drafts)
                self.assertFalse(panel._folder_expanded["source"])

    def test_folder_drops_onto_self_or_descendants_are_ignored(self):
        for cls, _, save, _, names in self.libraries():
            with self.subTest(panel=cls.__name__):
                save("source/nested/child", "[]")
                panel = self.panel(cls)
                before = names()
                with patch("makeproject.ui.panels.QMessageBox.warning") as warning:
                    self.assertFalse(self.drop(panel, "source", "source"))
                    self.assertFalse(self.drop(panel, "source", "source/nested"))
                    self.assertFalse(self.drop(panel, "source", "source/nested/child"))
                    warning.assert_not_called()
                self.assertEqual(names(), before)

    def test_folder_mouse_press_supplies_folder_mime_when_drag_starts(self):
        for cls, _, _, create, _ in self.libraries():
            with self.subTest(panel=cls.__name__):
                create("source")
                panel = self.panel(cls)
                point = panel.template_list.visualItemRect(self.item(panel, "source")).center()
                QTest.mousePress(panel.template_list.viewport(), Qt.MouseButton.LeftButton, pos=point)
                with patch("PyQt6.QtGui.QDrag") as drag_class:
                    panel._start_drag()
                    mime = drag_class.return_value.setMimeData.call_args.args[0]
                    self.assertEqual(bytes(mime.data(panel._template_mime)), b"source")
                    self.assertEqual(bytes(mime.data(panel._template_mime + "-kind")), b"folder")

    def test_project_folder_move_preserves_window_editor_and_saved_selection(self):
        library.save_project_template("source/current", "- saved.txt")
        library.create_project_template_folder("destination")
        for target in ("cleanup_updates", "get_app_path"):
            patcher = patch(f"makeproject.ui.window.{target}", return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)
        window = MakeProjectWindow()
        window.show()
        APP.processEvents()

        def close():
            window._force_quit = True
            window.close()
            window._preview_controller._thread.join(2)
            window.deleteLater()
            APP.processEvents()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        self.addCleanup(close)
        window._load_project_template("source/current")
        editor = window.yaml_editor
        editor.moveCursor(editor.textCursor().MoveOperation.End)
        editor.insertPlainText("\n- unsaved.txt")
        before = editor.toPlainText()
        cursor = editor.textCursor().position()
        panel = window.project_templates_panel
        panel.refresh_list(immediate=True)
        self.assertTrue(self.drop(panel, "source", "destination"))
        self.assertEqual(panel._current_template, "destination/source/current")
        self.assertEqual(library.get_preference("last_template"), "destination/source/current")
        self.assertEqual(editor.toPlainText(), before)
        self.assertEqual(editor.textCursor().position(), cursor)
        self.assertTrue(editor.document().isUndoAvailable())
        editor.undo()
        self.assertEqual(editor.toPlainText(), "- saved.txt")
