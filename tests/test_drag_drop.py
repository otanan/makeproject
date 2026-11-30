"""Exercise filesystem moves and editing state through actual Qt panels."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
from unittest.mock import patch
import unittest

from PyQt6.QtCore import Qt, QMimeData, QPointF, QEvent
from PyQt6.QtGui import QDropEvent, QFocusEvent
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest

from makeproject import library
from makeproject.template_engine import FileNode
from makeproject.ui.panels import (
    ProjectTemplatesPanel, FileTemplatesPanel, DetailsPanel, PreviewPanel, ROLE_ITEM_PATH,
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
