"""Exercise filesystem moves and editing state through actual Qt panels."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
from unittest.mock import patch
import unittest

from PyQt6.QtCore import Qt, QMimeData, QPoint, QPointF, QEvent, QUrl
from PyQt6.QtGui import QDragLeaveEvent, QDragMoveEvent, QDropEvent, QFocusEvent
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest

from makeproject import library
from makeproject.template_engine import FileNode
from makeproject.ui.panels import (
    ProjectTemplatesPanel, FileTemplatesPanel, DetailsPanel, PreviewPanel, ROLE_ITEM_PATH,
    ROLE_ITEM_TYPE,
)
from makeproject.ui.template_items import TemplateListItem
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class PanelTests(StorageTestCase):
    def panel(self, cls=FileTemplatesPanel):
        panel = cls()
        panel.resize(720, 600)
        panel.show()
        panel.refresh_list(immediate=True)
        APP.processEvents()

        def close():
            panel._refresh_timer.stop()
            panel._search_timer.stop()
            panel._click_timer.stop()
            panel.close()
            panel.deleteLater()
            APP.processEvents()
        self.addCleanup(close)
        return panel

    def item(self, panel, name):
        for index in range(panel.template_list.count()):
            item = panel.template_list.item(index)
            if item.data(ROLE_ITEM_PATH) == name:
                return item
        self.fail(f"Missing item: {name}")

    def drop(self, panel, name, target=None):
        data = QMimeData()
        data.setData(panel._template_mime, name.encode())
        if target is None:
            point = QPointF(10, panel.template_list.viewport().height() - 4)
        else:
            point = QPointF(panel.template_list.visualItemRect(self.item(panel, target)).center())
        event = QDropEvent(point, Qt.DropAction.MoveAction, data, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        panel._handle_drop(event)
        return event.isAccepted()

    def drag_fixture(self, cls):
        save = library.save_project_template if cls is ProjectTemplatesPanel else library.save_file_template
        create = library.create_project_template_folder if cls is ProjectTemplatesPanel else library.create_file_template_folder
        for name in ("source/moving", "root-a", "root-b", "target/a", "target/b", "target/nested/child"):
            save(name, "[]")
        create("empty")
        panel = self.panel(cls)
        panel._drag_source_name = "source/moving"
        panel._drag_source_kind = "template"
        return panel

    def row_widget(self, panel, path):
        return panel.template_list.itemWidget(self.item(panel, path))

    def highlighted_paths(self, panel, attribute):
        return {
            item.data(ROLE_ITEM_PATH)
            for index in range(panel.template_list.count())
            if (item := panel.template_list.item(index)) is not None
            and getattr(panel.template_list.itemWidget(item), attribute, False)
        }

    def action_item(self, panel):
        for index in range(panel.template_list.count()):
            item = panel.template_list.item(index)
            if item.data(ROLE_ITEM_TYPE) == "add_button":
                return item
        self.fail("Missing add-template/new-folder controls")

    def test_shared_root_tint_marks_peers_without_changing_selection_or_drafts(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.drag_fixture(cls)
                selected = self.item(panel, "source/moving")
                panel.template_list.setCurrentItem(selected)
                if cls is FileTemplatesPanel:
                    panel._load_template("source/moving")
                    panel.editor.insertPlainText("unsaved ")
                    content = panel.editor.toPlainText()
                    cursor = panel.editor.textCursor().position()
                    drafts = dict(panel._drafts)
                else:
                    panel.set_current_template("source/moving", "[]")
                    panel._draft_store["source/moving"] = "unsaved project"
                    drafts = dict(panel._draft_store)
                signals = []
                if cls is ProjectTemplatesPanel:
                    panel.template_selected.connect(signals.append)

                panel._update_drag_hover(self.item(panel, "root-a"))
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), {"root-a", "root-b"})
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), set())
                self.assertEqual(panel._drag_status.text(), "Move to top level")
                self.assertIs(panel.template_list.currentItem(), selected)
                self.assertEqual(panel._current_template, "source/moving")
                self.assertEqual(signals, [])
                if cls is FileTemplatesPanel:
                    self.assertEqual(panel.editor.toPlainText(), content)
                    self.assertEqual(panel.editor.textCursor().position(), cursor)
                    self.assertEqual(panel._drafts, drafts)
                    self.assertTrue(panel.editor.document().isUndoAvailable())
                else:
                    self.assertEqual(panel._draft_store, drafts)

    def test_destination_group_is_stable_across_peer_rows_and_blank_root_space(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.drag_fixture(cls)
                panel._update_drag_hover(self.item(panel, "root-a"))
                peer = self.row_widget(panel, "root-b")
                with patch.object(panel, "_clear_drag_hover", wraps=panel._clear_drag_hover) as clear, \
                     patch.object(peer, "set_tree_drop_peer", wraps=peer.set_tree_drop_peer) as repaint:
                    panel._update_drag_hover(self.item(panel, "root-b"))
                    panel._update_drag_hover(None)
                    clear.assert_not_called()
                    repaint.assert_not_called()
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), {"root-a", "root-b"})
                self.assertEqual(panel.template_list.viewport().styleSheet(), "")

    def test_stationary_pointer_feedback_follows_autoscroll_and_matches_drop_destination(self):
        for cls, copy in ((FileTemplatesPanel, False), (ProjectTemplatesPanel, False),
                          (FileTemplatesPanel, True)):
            with self.subTest(panel=cls.__name__, copy=copy):
                save = library.save_project_template if cls is ProjectTemplatesPanel else library.save_file_template
                for index in range(32):
                    save(f"bucket-{index:02d}/a", "[]")
                    save(f"bucket-{index:02d}/b", "[]")
                save("source/moving", "[]")
                panel = self.panel(cls)
                panel.resize(720, 360)
                APP.processEvents()
                viewport = panel.template_list.viewport()
                bar = panel.template_list.verticalScrollBar()
                bar.setValue(0)
                point = QPoint(30, viewport.height() - 8)
                mime = QMimeData()
                if copy:
                    incoming = self.base / "incoming.txt"
                    incoming.write_text("Finder contents")
                    mime.setUrls([QUrl.fromLocalFile(str(incoming))])
                    action = Qt.DropAction.CopyAction
                else:
                    mime.setData(panel._template_mime, b"source/moving")
                    panel._drag_source_name = "source/moving"
                    panel._drag_source_kind = "template"
                    action = Qt.DropAction.MoveAction
                move = QDragMoveEvent(point, action, mime, Qt.MouseButton.LeftButton,
                                      Qt.KeyboardModifier.NoModifier)
                panel.eventFilter(viewport, move)
                self.assertTrue(move.isAccepted())
                self.assertTrue(panel._drag_scroll_timer.isActive())
                self.assertEqual(panel._drag_hover_position, point)
                panel._drag_scroll_timer.stop()
                destinations = {panel._drop_folder(panel.template_list.itemAt(point))}
                for _ in range(8):
                    # Drive the connected timer callback without moving the
                    # mouse; no DragMove event arrives while autoscrolling.
                    panel._drag_scroll_timer.timeout.emit()
                    APP.processEvents()
                    destination = panel._drop_folder(panel.template_list.itemAt(point))
                    destinations.add(destination)
                    self.assertIsInstance(destination, str)
                    self.assertEqual(panel._drag_status.text(),
                                     f"{'Copy' if copy else 'Move'} to {destination}")
                    self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), {destination})
                    self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"),
                                     {f"{destination}/a", f"{destination}/b"})
                self.assertGreater(len(destinations), 1, "The stationary pointer must cross a folder boundary")
                self.assertGreater(bar.value(), 0)
                drop = QDropEvent(QPointF(point), action, mime, Qt.MouseButton.LeftButton,
                                  Qt.KeyboardModifier.NoModifier)
                if copy:
                    with patch("makeproject.ui.import_jobs.FileImportJob") as worker, \
                         patch("makeproject.ui.panels.QThreadPool.globalInstance") as pool:
                        panel.eventFilter(viewport, drop)
                        worker.assert_called_once_with([incoming], destination)
                        pool.return_value.start.assert_called_once_with(worker.return_value)
                    panel._finish_import([], [])
                else:
                    panel.eventFilter(viewport, drop)
                    names = library.list_project_templates() if cls is ProjectTemplatesPanel else library.list_file_template_names()
                    self.assertIn(f"{destination}/moving", names)
                    self.assertNotIn("source/moving", names)
                    delete = library.delete_project_template if cls is ProjectTemplatesPanel else library.delete_file_template
                    delete(f"{destination}/moving")
                self.assertTrue(drop.isAccepted())
                self.assertIsNone(panel._drag_hover_position)
                self.assertFalse(panel._drag_scroll_timer.isActive())

    def test_nested_destination_highlights_header_and_direct_files_only(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.drag_fixture(cls)
                panel._update_drag_hover(self.item(panel, "target/a"))
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), {"target/a", "target/b"})
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), {"target"})
                self.assertEqual(panel._drag_status.text(), "Move to target")
                panel._update_drag_hover(self.item(panel, "target/nested/child"))
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), {"target/nested/child"})
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), {"target/nested"})
                self.assertIn("target", panel._drag_status.text())
                self.assertIn("nested", panel._drag_status.text())

    def test_empty_folder_placeholder_stays_neutral_while_folder_header_is_destination(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.drag_fixture(cls)
                empty = next(panel.template_list.item(index) for index in range(panel.template_list.count())
                             if panel.template_list.item(index).data(ROLE_ITEM_TYPE) == "empty"
                             and panel.template_list.item(index).data(ROLE_ITEM_PATH) == "empty")
                panel._update_drag_hover(empty)
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), {"empty"})
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), set())
                widget = panel.template_list.itemWidget(empty)
                self.assertFalse(widget._tree_drop_target)
                self.assertFalse(widget._tree_drop_peer)
                self.assertEqual(widget.styleSheet(), "")
                self.assertEqual(panel._drag_status.text(), "Move to empty")

    def test_drop_on_a_peer_commits_to_parent_and_clears_drag_feedback(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.drag_fixture(cls)
                target = self.item(panel, "target/a")
                panel._update_drag_hover(target)
                mime = QMimeData()
                mime.setData(panel._template_mime, b"source/moving")
                point = panel.template_list.visualItemRect(target).center()
                event = QDropEvent(QPointF(point), Qt.DropAction.MoveAction, mime,
                                   Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                panel.eventFilter(panel.template_list.viewport(), event)
                self.assertTrue(event.isAccepted())
                self.assertEqual(event.dropAction(), Qt.DropAction.MoveAction)
                names = library.list_project_templates() if cls is ProjectTemplatesPanel else library.list_file_template_names()
                self.assertIn("target/moving", names)
                self.assertNotIn("source/moving", names)
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), set())
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), set())
                self.assertTrue(panel._drag_feedback.isHidden())
                self.assertTrue(panel.template_list.itemWidget(self.action_item(panel)).isEnabled())

    def test_collapsed_or_filtered_out_files_do_not_receive_drop_tint(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.drag_fixture(cls)
                panel._on_folder_toggled("target", False)
                panel._update_drag_hover(self.item(panel, "target"))
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), set())
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), {"target"})
                panel._search_filter = "root-a"
                panel.refresh_list(immediate=True)
                panel._update_drag_hover(self.item(panel, "root-a"))
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), {"root-a"})

    def test_same_parent_and_folder_descendants_clear_valid_destination_feedback(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.drag_fixture(cls)
                panel._update_drag_hover(self.item(panel, "root-a"))
                self.assertFalse(panel._update_drag_hover(self.item(panel, "source")))
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), set())
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), set())
                panel._drag_source_name = "target"
                panel._drag_source_kind = "folder"
                for path in ("target", "target/nested", "target/nested/child"):
                    self.assertFalse(panel._update_drag_hover(self.item(panel, path)))
                    self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), set())
                    self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), set())

    def test_action_row_rejects_internal_hover_and_drop_without_moving_source(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.drag_fixture(cls)
                panel._update_drag_hover(self.item(panel, "root-a"))
                action = self.action_item(panel)
                self.assertFalse(panel._update_drag_hover(action))
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), set())
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), set())
                self.assertEqual(panel.template_list.itemWidget(action).styleSheet(), "")
                self.assertFalse(panel.template_list.itemWidget(action).isEnabled())
                point = panel.template_list.visualItemRect(action).center()
                mime = QMimeData()
                mime.setData(panel._template_mime, b"source/moving")
                move = QDragMoveEvent(point, Qt.DropAction.MoveAction, mime,
                                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                panel.eventFilter(panel.template_list.viewport(), move)
                self.assertFalse(move.isAccepted())
                drop = QDropEvent(QPointF(point), Qt.DropAction.MoveAction, mime,
                                  Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                panel._handle_drop(drop)
                self.assertFalse(drop.isAccepted())
                names = library.list_project_templates() if cls is ProjectTemplatesPanel else library.list_file_template_names()
                self.assertIn("source/moving", names)
                self.assertNotIn("moving", names)

    def test_action_row_rejects_finder_import_and_does_not_start_worker(self):
        panel = self.drag_fixture(FileTemplatesPanel)
        panel._drag_source_name = None
        panel._drag_source_kind = None
        source = self.base / "incoming.txt"
        source.write_text("Finder original")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(source))])
        point = panel.template_list.visualItemRect(self.action_item(panel)).center()
        move = QDragMoveEvent(point, Qt.DropAction.CopyAction, mime,
                              Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        panel.eventFilter(panel.template_list.viewport(), move)
        self.assertFalse(move.isAccepted())
        drop = QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime,
                          Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        with patch("makeproject.ui.import_jobs.FileImportJob") as worker:
            panel._import_dropped_urls(drop, point)
            worker.assert_not_called()
        self.assertFalse(drop.isAccepted())
        self.assertIsNone(panel._import_job)
        self.assertTrue(panel.template_list.isEnabled())
        self.assertFalse((self.files / "incoming.txt").exists())
        self.assertEqual(source.read_text(), "Finder original")

    def test_drag_leave_and_cancel_clear_peer_tints_and_feedback(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.drag_fixture(cls)
                panel._update_drag_hover(self.item(panel, "target/a"))
                panel.eventFilter(panel.template_list.viewport(), QDragLeaveEvent())
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), set())
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), set())
                self.assertTrue(panel._drag_feedback.isHidden())
                self.assertTrue(panel.template_list.itemWidget(self.action_item(panel)).isEnabled())

                def cancel(*args):
                    panel._update_drag_hover(self.item(panel, "root-a"))
                    return Qt.DropAction.IgnoreAction

                with patch("PyQt6.QtGui.QDrag.exec", side_effect=cancel):
                    panel._start_drag()
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_peer"), set())
                self.assertEqual(self.highlighted_paths(panel, "_tree_drop_target"), set())
                self.assertTrue(panel._drag_feedback.isHidden())
                self.assertIsNone(panel._drag_source_name)
                self.assertTrue(panel.template_list.itemWidget(self.action_item(panel)).isEnabled())

    def test_blank_space_drop_moves_to_root_and_preserves_draft(self):
        library.save_file_template("folder/a.py", "saved")
        panel = self.panel()
        panel._load_template("folder/a.py")
        panel.editor.setPlainText("unsaved")
        panel._drafts["folder/a.py"] = "unsaved"
        panel.refresh_list(immediate=True)
        self.assertTrue(self.drop(panel, "folder/a.py"))
        self.assertEqual(panel._current_template, "a.py")
        self.assertEqual(panel._drafts, {"a.py": "unsaved"})
        self.assertEqual(panel.editor.toPlainText(), "unsaved")
        self.assertEqual(library.get_file_template("a.py"), "saved")

    def test_drop_on_sibling_does_not_create_surprise_folder(self):
        library.save_file_template("a.py", "first")
        library.save_file_template("b.py", "second")
        panel = self.panel()
        self.assertFalse(self.drop(panel, "a.py", "b.py"))
        self.assertEqual(library.list_file_template_names(), ["a.py", "b.py"])
        self.assertEqual(library.list_file_template_folders(), [])

    def test_drop_onto_folder_moves_file_and_accepts_action(self):
        library.save_file_template("a.py", "first")
        library.create_file_template_folder("folder")
        panel = self.panel()
        self.assertTrue(self.drop(panel, "a.py", "folder"))
        self.assertEqual(library.list_file_template_names(), ["folder/a.py"])

    def test_project_folder_rename_emits_every_new_path_and_keeps_drafts(self):
        library.save_project_template("old/a", "[]")
        library.save_project_template("old/b", "[]")
        panel = self.panel(ProjectTemplatesPanel)
        panel._draft_store["old/b"] = "draft"
        panel._current_template = "old/a"
        renamed = []
        panel.template_renamed.connect(lambda old, new: renamed.append((old, new)))
        panel._on_folder_rename_confirmed("old", "new")
        self.assertEqual(panel._current_template, "new/a")
        self.assertEqual(panel._draft_store, {"new/b": "draft"})
        self.assertEqual(set(renamed), {("old/a", "new/a"), ("old/b", "new/b")})

    def test_nested_file_rename_keeps_parent_and_binary_content(self):
        content = b"%PDF-1.4 ASCII document"
        library.save_file_template("outer/inner/paper.pdf", content)
        panel = self.panel()
        panel._load_template("outer/inner/paper.pdf")
        panel._on_rename_confirmed("outer/inner/paper.pdf", "new.pdf")
        self.assertEqual(library.get_file_template("outer/inner/new.pdf"), content)
        self.assertEqual(panel._current_template, "outer/inner/new.pdf")

    def test_save_binary_is_noop_and_new_template_is_editable(self):
        content = b"\x89PNG\x00\xff"
        library.save_file_template("image.png", content)
        panel = self.panel()
        panel._load_template("image.png")
        self.assertTrue(panel.editor.isReadOnly())
        panel.save_current_template()
        self.assertEqual(library.get_file_template("image.png"), content)
        panel._create_new_template()
        self.assertFalse(panel.editor.isReadOnly())
        self.assertNotIn("Binary file", panel.editor.placeholderText())

    def test_dirty_indicator_does_not_rebuild_list(self):
        library.save_file_template("a.py", "saved")
        panel = self.panel()
        panel._load_template("a.py")
        panel.refresh_list(immediate=True)
        item = self.item(panel, "a.py")
        with patch.object(panel, "refresh_list") as refresh:
            panel.editor.insertPlainText("changed")
            refresh.assert_not_called()
        self.assertIs(self.item(panel, "a.py"), item)
        self.assertTrue(panel.template_list.itemWidget(item)._has_unsaved)

    def test_search_reveals_matches_in_collapsed_folder(self):
        library.save_file_template("folder/match.py", "")
        panel = self.panel()
        panel._folder_expanded["folder"] = False
        panel._search_filter = "match"
        panel.refresh_list(immediate=True)
        self.assertIsNotNone(self.item(panel, "folder/match.py"))
        self.assertFalse(panel._folder_expanded["folder"])

    def test_details_metadata_update_preserves_focus_selection_and_undo(self):
        panel = DetailsPanel()
        panel.resize(400, 300)
        panel.show()
        self.addCleanup(panel.close)
        panel.set_custom_fields([{"token": "one", "label": "One"}], animate=False)
        field = panel._custom_fields["one"]["widget"]
        field.setFocus()
        QTest.keyClicks(field, "value")
        field.setSelection(1, 2)
        panel.set_custom_fields([
            {"token": "two", "label": "Two"}, {"token": "one", "label": "Updated"},
        ], animate=False)
        self.assertIs(panel._custom_fields["one"]["widget"], field)
        self.assertEqual(field.selectedText(), "al")
        field.undo()
        self.assertEqual(field.text(), "")

    def test_preview_content_update_keeps_existing_tree_items(self):
        panel = PreviewPanel()
        self.addCleanup(panel.close)
        root = FileNode(name="", is_folder=True, children=[
            FileNode(name="src", is_folder=True, children=[
                FileNode(name="main.py", content="print('before')"),
            ]),
        ])
        panel.update_tree(root)
        folder = panel.tree.topLevelItem(0)
        file_item = folder.child(0)
        panel.tree.setCurrentItem(file_item)
        root.children[0].children[0].content = "print('after')"
        panel.update_tree(root)
        self.assertIs(panel.tree.topLevelItem(0), folder)
        self.assertIs(panel.tree.currentItem(), file_item)
        self.assertEqual(panel.content_view.toPlainText(), "print('after')")
        self.assertEqual(panel.content_view._filename, "src/main.py")
        with patch.object(panel.content_view, "setPlainText") as replace:
            panel.update_tree(root)
            replace.assert_not_called()

    def test_context_menu_focus_does_not_commit_inline_rename(self):
        item = TemplateListItem("old", editable=True)
        self.addCleanup(item.deleteLater)
        item.name_edit.setText("new")
        result = []
        item.name_edited.connect(lambda old, new: result.append((old, new)))
        event = QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.PopupFocusReason)
        item.eventFilter(item.name_edit, event)
        self.assertEqual(result, [])
        item._confirm_or_cancel()
        self.assertEqual(result, [("old", "new")])


if __name__ == "__main__":
    unittest.main()
