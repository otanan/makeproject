"""Renames/moves keep saved references, open documents, and drafts synchronized."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from unittest.mock import patch
from PyQt6.QtCore import QEvent
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QApplication
from makeproject import library
from makeproject.ui.window import MakeProjectWindow
from test_library import StorageTestCase

APP = QApplication.instance() or QApplication([])


class RefactorUITests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()
        for target in ('cleanup_updates', 'get_app_path'):
            patcher = patch('makeproject.ui.window.' + target, return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = MakeProjectWindow()
        self.window.show()
        APP.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window._force_quit = True
        self.window.close()
        self.window._preview_controller._thread.join(2)
        self.window.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def source_project(self, text='- file_template: source/a.typ\n'):
        library.save_file_template('source/a.typ', 'Example')
        library.save_project_template('main', text)
        self.window._load_project_template('main')
        self.window.project_templates_panel.refresh_list(immediate=True)
        self.window.file_templates_panel.refresh_list(immediate=True)
        return self.window.file_templates_panel

    def test_file_move_updates_saved_projects_live_editor_and_cached_drafts(self):
        panel = self.source_project()
        library.create_file_template_folder('destination')
        library.save_project_template('other', '- file_template: source/a.typ\n')
        self.window._project_template_drafts['other'] = '# keep my draft\n- file_template: source/a.typ\n'
        self.window.yaml_editor.insertPlainText('# active unsaved edit\n')
        self.assertTrue(panel._move_template('source/a.typ', 'destination'))
        self.assertEqual(library.load_project_template('main'), '- file_template: destination/a.typ\n')
        self.assertEqual(library.load_project_template('other'), '- file_template: destination/a.typ\n')
        self.assertIn('# active unsaved edit', self.window.yaml_editor.toPlainText())
        self.assertIn('destination/a.typ', self.window.yaml_editor.toPlainText())
        self.assertEqual(self.window._project_template_drafts['other'], '# keep my draft\n- file_template: destination/a.typ\n')
        self.assertTrue(self.window.project_templates_panel.has_unsaved_changes())

    def test_clean_document_stays_clean_after_file_rename(self):
        panel = self.source_project()
        panel._on_rename_confirmed('source/a.typ', 'b.typ')
        self.assertEqual(self.window.yaml_editor.toPlainText(), '- file_template: source/b.typ\n')
        self.assertFalse(self.window.project_templates_panel._has_unsaved_changes)
        self.assertNotIn('main', self.window._project_template_drafts)
        self.assertTrue((self.files / 'source/b.typ').exists())

    def test_folder_move_rewrites_subtree_and_keeps_editor_selection(self):
        panel = self.source_project('# 😀\n- file_template: source/a.typ\n- file: output\n  template: source/nested/b.txt\n')
        library.save_file_template('source/nested/b.txt', 'B')
        library.create_file_template_folder('destination')
        cursor = self.window.yaml_editor.textCursor()
        cursor.setPosition(len('# 😀\n'.encode('utf-16-le')) // 2)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfLine, QTextCursor.MoveMode.KeepAnchor)
        self.window.yaml_editor.setTextCursor(cursor)
        self.assertTrue(panel._move_folder('source', 'destination'))
        self.assertEqual(self.window.yaml_editor.textCursor().selectedText(), '- file_template: destination/source/a.typ')
        self.assertIn('template: destination/source/nested/b.txt', self.window.yaml_editor.toPlainText())
        self.assertFalse(self.window.project_templates_panel._has_unsaved_changes)

    def test_project_rename_updates_includes_and_current_name(self):
        self.source_project()
        library.save_project_template('uses-main', '- project_template: main\n')
        self.window.project_templates_panel._on_rename_confirmed('main', 'renamed')
        self.assertEqual(self.window.project_templates_panel._current_template, 'renamed')
        self.assertEqual(library.load_project_template('uses-main'), '- project_template: renamed\n')
        self.assertEqual(self.window.yaml_editor.toPlainText(), '- file_template: source/a.typ\n')

    def test_project_folder_move_updates_includes_in_active_unsaved_draft(self):
        self.source_project()
        library.save_project_template('included/child', '- child.txt\n')
        library.create_project_template_folder('destination')
        self.window.yaml_editor.setPlainText('- project_template: included/child\n# keep\n')
        self.assertTrue(self.window.project_templates_panel._move_folder('included', 'destination'))
        self.assertEqual(self.window.yaml_editor.toPlainText(), '- project_template: destination/included/child\n# keep\n')
        self.assertTrue(self.window.project_templates_panel._has_unsaved_changes)

    def test_invalid_active_reference_yaml_blocks_rename_without_mutating_source(self):
        panel = self.source_project()
        self.window.yaml_editor.setPlainText('- file_template: "source/a.typ\n')
        before = self.window.yaml_editor.toPlainText()
        with patch('makeproject.ui.panels.QMessageBox.warning') as warning:
            panel._on_rename_confirmed('source/a.typ', 'b.typ')
        warning.assert_called_once()
        self.assertTrue((self.files / 'source/a.typ').exists())
        self.assertFalse((self.files / 'source/b.typ').exists())
        self.assertEqual(self.window.yaml_editor.toPlainText(), before)
        self.assertEqual(library.load_project_template('main'), '- file_template: source/a.typ\n')

    def test_collision_does_not_change_live_references(self):
        panel = self.source_project()
        library.save_file_template('source/b.typ', 'keep')
        before = self.window.yaml_editor.toPlainText()
        with patch('makeproject.ui.panels.QMessageBox.warning'):
            panel._on_rename_confirmed('source/a.typ', 'b.typ')
        self.assertEqual(self.window.yaml_editor.toPlainText(), before)
        self.assertEqual(library.get_file_template('source/b.typ'), 'keep')

    def test_invalid_cached_baseline_blocks_rename_before_filesystem_commit(self):
        panel = self.source_project()
        self.window.project_templates_panel._original_content = '- file_template: "source/a.typ\n'
        before = self.window.yaml_editor.toPlainText()
        with patch('makeproject.ui.panels.QMessageBox.warning') as warning:
            panel._on_rename_confirmed('source/a.typ', 'b.typ')
        warning.assert_called_once()
        self.assertTrue((self.files / 'source/a.typ').exists())
        self.assertFalse((self.files / 'source/b.typ').exists())
        self.assertEqual(self.window.yaml_editor.toPlainText(), before)
        self.assertEqual(library.load_project_template('main'), before)

    def test_invalid_saved_reference_shows_one_error_and_keeps_source(self):
        panel = self.source_project()
        library.save_project_template('broken', '- file_template: "source/a.typ\n')
        before = self.window.yaml_editor.toPlainText()
        with patch('makeproject.ui.panels.QMessageBox.warning') as warning:
            panel._on_rename_confirmed('source/a.typ', 'b.typ')
        warning.assert_called_once()
        self.assertIn('broken.yaml', warning.call_args.args[2])
        self.assertTrue((self.files / 'source/a.typ').exists())
        self.assertFalse((self.files / 'source/b.typ').exists())
        self.assertEqual(self.window.yaml_editor.toPlainText(), before)
        self.assertEqual(library.load_project_template('main'), before)

    def test_project_rename_with_yaml_extension_keeps_live_and_saved_references_equal(self):
        self.source_project()
        library.save_project_template('caller', '- project_template: main.yaml\n')
        self.window._load_project_template('caller')
        self.window.project_templates_panel._on_rename_confirmed('main', 'renamed.yaml')
        expected = '- project_template: renamed.yaml\n'
        self.assertEqual(library.load_project_template('caller'), expected)
        self.assertEqual(self.window.yaml_editor.toPlainText(), expected)
        self.assertIn('renamed', library.list_project_templates())
        self.assertFalse(self.window.project_templates_panel._has_unsaved_changes)
