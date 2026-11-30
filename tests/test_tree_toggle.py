"""Folder toggles preserve rows, nested state, and visible empty branches."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from unittest.mock import patch
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QApplication
from makeproject import library
from makeproject.ui.panels import FileTemplatesPanel, ProjectTemplatesPanel, ROLE_ITEM_PATH, ROLE_ITEM_TYPE, ROLE_TREE_DEPTH
from test_library import StorageTestCase

APP = QApplication.instance() or QApplication([])


class TreeToggleTests(StorageTestCase):
    def panel(self, cls=FileTemplatesPanel):
        panel = cls()
        panel.resize(800, 700)
        panel.show()
        panel.refresh_list(immediate=True)
        APP.processEvents()
        self.addCleanup(self.close_panel, panel)
        return panel

    def close_panel(self, panel):
        for timer in (panel._refresh_timer, panel._search_timer, panel._click_timer):
            timer.stop()
        panel.close()
        panel.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def item(self, panel, kind, path):
        return panel._tree_items[(kind, path)]

    def visible(self, panel):
        return [(panel.template_list.item(i).data(ROLE_ITEM_TYPE), panel.template_list.item(i).data(ROLE_ITEM_PATH))
                for i in range(panel.template_list.count()) if not panel.template_list.item(i).isHidden()]

    def test_toggling_retains_unrelated_rows_and_nested_expansion_states(self):
        for cls, save in ((FileTemplatesPanel, library.save_file_template), (ProjectTemplatesPanel, library.save_project_template)):
            with self.subTest(panel=cls.__name__):
                save('outer/inner/a', '[]')
                save('outer/b', '[]')
                save('other/c', '[]')
                panel = self.panel(cls)
                row = self.item(panel, 'template', 'other/c')
                widget = panel.template_list.itemWidget(row)
                with patch.object(panel, 'refresh_list') as refresh:
                    panel._on_folder_toggled('outer/inner', False)
                    panel._on_folder_toggled('outer', False)
                    panel._on_folder_toggled('outer', True)
                refresh.assert_not_called()
                self.assertIs(panel.template_list.itemWidget(row), widget)
                self.assertTrue(self.item(panel, 'template', 'outer/inner/a').isHidden())
                self.assertFalse(self.item(panel, 'template', 'outer/b').isHidden())
                self.assertFalse(panel._folder_expanded['outer/inner'])

    def test_initially_collapsed_branch_is_created_lazily_and_only_once(self):
        library.save_file_template('outer/inner/a.py', 'a')
        library.save_file_template('root.py', 'root')
        panel = self.panel()
        panel._folder_expanded['outer'] = False
        panel.refresh_list(immediate=True)
        self.assertNotIn(('folder', 'outer/inner'), panel._tree_items)
        panel._on_folder_toggled('outer', True)
        item = self.item(panel, 'template', 'outer/inner/a.py')
        self.assertEqual(item.data(ROLE_TREE_DEPTH), 2)
        self.assertLess(panel.template_list.row(item), panel.template_list.row(self.item(panel, 'template', 'root.py')))
        panel._on_folder_toggled('outer', False)
        panel._on_folder_toggled('outer', True)
        self.assertIs(self.item(panel, 'template', 'outer/inner/a.py'), item)

    def test_expanded_empty_folder_has_terminal_child_and_correct_drop_target(self):
        for cls, create, save in ((FileTemplatesPanel, library.create_file_template_folder, library.save_file_template),
                                   (ProjectTemplatesPanel, library.create_project_template_folder, library.save_project_template)):
            with self.subTest(panel=cls.__name__):
                create('empty')
                save('following', '[]')
                panel = self.panel(cls)
                item = self.item(panel, 'empty', 'empty')
                self.assertEqual(panel.template_list.itemWidget(item).label.text(), 'Empty folder')
                self.assertEqual(item.data(ROLE_TREE_DEPTH), 1)
                self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsSelectable)
                self.assertEqual(panel._drop_folder(item), 'empty')
                panel._select_item_by_path('empty')
                panel._handle_tree_navigation(Qt.Key.Key_Right)
                self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_TYPE), 'folder')
                panel._on_folder_toggled('empty', False)
                self.assertTrue(item.isHidden())
                panel._on_folder_toggled('empty', True)
                self.assertFalse(item.isHidden())

    def test_external_addition_and_removal_are_reflected_when_reopening(self):
        library.save_file_template('folder/original.py', 'original')
        panel = self.panel()
        panel._on_folder_toggled('folder', False)
        (self.files / 'folder/new.py').write_text('new')
        panel._on_folder_toggled('folder', True)
        self.assertIn(('template', 'folder/new.py'), self.visible(panel))
        panel._on_folder_toggled('folder', False)
        (self.files / 'folder/new.py').unlink()
        (self.files / 'folder/original.py').unlink()
        panel._on_folder_toggled('folder', True)
        self.assertIn(('empty', 'folder'), self.visible(panel))
        self.assertNotIn(('template', 'folder/new.py'), self.visible(panel))

    def test_search_navigation_skips_collapsed_descendants_and_empty_hints(self):
        library.create_file_template_folder('empty')
        library.save_file_template('outer/a.py', 'a')
        library.save_file_template('z.py', 'z')
        panel = self.panel()
        panel._on_folder_toggled('outer', False)
        panel._select_item_by_path('empty')
        panel._navigate_visible_row(1)
        self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), 'outer')
        panel._navigate_visible_row(1)
        self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), 'z.py')
        panel._navigate_visible_row(-1)
        self.assertEqual(panel.template_list.currentItem().data(ROLE_ITEM_PATH), 'outer')

    def test_new_entry_replaces_empty_hint_until_canceled(self):
        library.create_file_template_folder('empty')
        panel = self.panel()
        panel._create_new_template(folder='empty')
        panel.refresh_list(immediate=True)
        self.assertNotIn(('empty', 'empty'), self.visible(panel))
        self.assertIn(('template', ''), self.visible(panel))
        panel._on_new_name_canceled('')
        panel.refresh_list(immediate=True)
        self.assertIn(('empty', 'empty'), self.visible(panel))
