"""Names requested by explicit actions receive focus after popup restoration."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMenu

from makeproject import library
from makeproject.ui.panels import FileTemplatesPanel, ProjectTemplatesPanel, ROLE_ITEM_PATH
from makeproject.ui.window import MakeProjectWindow
from test_library import StorageTestCase
from test_media_preview import image_bytes


APP = QApplication.instance() or QApplication([])


class NameFocusTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()

    def panel(self, cls=FileTemplatesPanel):
        panel = cls()
        panel.resize(760, 640)
        panel.show()
        panel.refresh_list(immediate=True)
        APP.processEvents()
        panel.activateWindow()
        APP.setActiveWindow(panel)
        APP.processEvents()
        self.addCleanup(self.close_panel, panel)
        return panel

    def close_panel(self, panel):
        for name in ('_refresh_timer', '_search_timer', '_click_timer'):
            getattr(panel, name).stop()
        panel.close()
        panel.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def row(self, panel, path):
        for index in range(panel.template_list.count()):
            item = panel.template_list.item(index)
            if item.data(ROLE_ITEM_PATH) == path:
                return panel.template_list.itemWidget(item)
        self.fail(f'Missing row {path!r}')

    def wait_for_focus(self, field):
        for _ in range(50):
            APP.processEvents()
            if field.hasFocus():
                return
            QTest.qWait(10)
        self.fail(f'Name field has no focus; actual focus: {APP.focusWidget()}')

    def create_from_context_menu(self, panel, folder):
        for index in range(panel.template_list.count()):
            item = panel.template_list.item(index)
            if item.data(ROLE_ITEM_PATH) == folder:
                point = panel.template_list.visualItemRect(item).center()
                break
        else:
            self.fail(folder)

        def choose():
            menu = APP.activePopupWidget()
            if menu is None:
                QTimer.singleShot(10, choose)
                return
            action = next(action for action in menu.actions() if action.text() == 'New Folder')
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())

        QTimer.singleShot(0, choose)
        panel._show_context_menu(point)
        if APP.platformName() == 'offscreen':
            # The headless plugin cannot restore activation after a popup;
            # Cocoa does this natively (the same test runs without this branch).
            APP.setActiveWindow(panel)

    def test_real_context_menu_new_folder_focuses_selected_name(self):
        for cls, create in (
            (FileTemplatesPanel, library.create_file_template_folder),
            (ProjectTemplatesPanel, library.create_project_template_folder),
        ):
            with self.subTest(panel=cls.__name__):
                create('outer')
                panel = self.panel(cls)
                self.create_from_context_menu(panel, 'outer')
                field = self.row(panel, 'outer/New Folder').name_edit
                self.wait_for_focus(field)
                self.assertEqual(field.selectedText(), 'New Folder')
                QTest.keyClicks(field, 'renamed')
                QTest.keyClick(field, Qt.Key.Key_Return)
                panel.refresh_list(immediate=True)
                self.assertIsNone(self.row(panel, 'outer/renamed').name_edit)

    def test_focus_waits_for_popup_and_does_not_return_after_editing_elsewhere(self):
        panel = self.panel()
        menu = QMenu(panel)
        menu.addAction('Open menu')
        menu.popup(panel.mapToGlobal(panel.rect().center()))
        APP.processEvents()
        panel._create_new_folder()
        field = self.row(panel, 'New Folder').name_edit
        QTest.qWait(30)
        self.assertFalse(field.hasFocus())
        self.assertTrue(field._initial_focus_pending)
        menu.close()
        if APP.platformName() == 'offscreen':
            APP.setActiveWindow(panel)
        self.wait_for_focus(field)
        self.assertEqual(field.selectedText(), 'New Folder')
        QTest.keyClick(field, Qt.Key.Key_Escape)
        panel.editor.setFocus()
        QTest.qWait(100)
        self.assertTrue(panel.editor.hasFocus())
        menu.deleteLater()

    def test_library_refresh_keeps_window_active_and_existing_field_focused(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                panel.search_box.setFocus()
                self.assertTrue(panel.search_box.hasFocus())
                panel.refresh_list(immediate=True)
                APP.processEvents()
                self.assertIs(APP.activeWindow(), panel)
                self.assertTrue(panel.search_box.hasFocus())

    def test_new_template_name_focuses_without_fixed_delay(self):
        for cls in (FileTemplatesPanel, ProjectTemplatesPanel):
            with self.subTest(panel=cls.__name__):
                panel = self.panel(cls)
                panel._create_new_template()
                panel.refresh_list(immediate=True)
                field = self.row(panel, '').name_edit
                self.wait_for_focus(field)
                QTest.keyClicks(field, 'new-name')
                self.assertEqual(field.text(), 'new-name')

    def test_refresh_preserves_typing_and_does_not_reclaim_focus_from_search(self):
        panel = self.panel(ProjectTemplatesPanel)
        panel._create_new_template()
        panel.refresh_list(immediate=True)
        field = self.row(panel, '').name_edit
        self.wait_for_focus(field)
        QTest.keyClicks(field, 'Work in progress')
        field.setCursorPosition(4)
        panel.refresh_list(immediate=True)
        field = self.row(panel, '').name_edit
        self.wait_for_focus(field)
        self.assertEqual(field.text(), 'Work in progress')
        self.assertEqual(field.cursorPosition(), 4)
        self.assertEqual(field.selectedText(), '')
        panel.search_box.setFocus()
        panel.refresh_list(immediate=True)
        APP.processEvents()
        field = self.row(panel, '').name_edit
        self.assertEqual(field.text(), 'Work in progress')
        self.assertEqual(field.cursorPosition(), 4)
        self.assertTrue(panel.search_box.hasFocus())

    def test_duplicate_text_selects_name_keeps_original_draft_and_can_rename(self):
        library.save_file_template('nested/example.py', 'saved')
        panel = self.panel()
        panel._load_template('nested/example.py')
        panel.editor.setPlainText('unsaved original')
        panel._duplicate_template('nested/example.py')
        field = self.row(panel, 'nested/example (1).py').name_edit
        self.wait_for_focus(field)
        self.assertEqual(field.selectedText(), 'example (1).py')
        self.assertEqual(panel._drafts['nested/example.py'], 'unsaved original')
        self.assertEqual(library.get_file_template('nested/example.py'), 'saved')
        QTest.keyClicks(field, 'copy.py')
        QTest.keyClick(field, Qt.Key.Key_Return)
        self.assertEqual(library.get_file_template('nested/copy.py'), 'saved')
        self.assertEqual(panel._current_template, 'nested/copy.py')

    def test_duplicate_binary_previews_copy_and_escape_keeps_safe_name(self):
        content = image_bytes()
        library.save_file_template('picture.png', content)
        panel = self.panel()
        panel._duplicate_template('picture.png')
        field = self.row(panel, 'picture (1).png').name_edit
        self.wait_for_focus(field)
        self.assertEqual(field.selectedText(), 'picture (1).png')
        self.assertIs(panel._editor_stack.currentWidget(), panel.media_preview)
        self.assertFalse(panel.media_preview.canvas.image.isNull())
        QTest.keyClick(field, Qt.Key.Key_Escape)
        self.assertEqual(library.get_file_template('picture.png'), content)
        self.assertEqual(library.get_file_template('picture (1).png'), content)
        self.assertIsNone(panel._renaming_template)

    def test_project_duplicate_selects_name_and_preserves_original_window_draft(self):
        library.save_project_template('nested/Example', '- saved.txt')
        window = MakeProjectWindow()
        window.show()
        window.activateWindow()
        APP.setActiveWindow(window)
        APP.processEvents()
        self.addCleanup(self.close_window, window)
        window._load_project_template('nested/Example')
        window.yaml_editor.setPlainText('- unsaved.txt')
        panel = window.project_templates_panel
        panel._duplicate_template('nested/Example')
        field = self.row(panel, 'nested/Example (1)').name_edit
        self.wait_for_focus(field)
        self.assertEqual(field.selectedText(), 'Example (1)')
        self.assertEqual(window._project_template_drafts['nested/Example'], '- unsaved.txt')
        QTest.keyClicks(field, 'Renamed')
        QTest.keyClick(field, Qt.Key.Key_Return)
        self.assertEqual(library.load_project_template('nested/Renamed'), '- saved.txt')
        self.assertEqual(panel._current_template, 'nested/Renamed')
        self.assertEqual(library.load_project_template('nested/Example'), '- saved.txt')

    def close_window(self, window):
        window._force_quit = True
        window.close()
        window.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
