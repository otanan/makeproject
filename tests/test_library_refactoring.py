"""Renaming library items updates YAML references as a recoverable transaction."""

import json
from pathlib import Path
from unittest.mock import patch

from makeproject import library
from test_library import StorageTestCase


class LibraryRefactoringTests(StorageTestCase):
    def assert_no_recovery_files(self):
        self.assertEqual(list(self.projects.glob('.makeproject-refactor-*')), [])

    def test_file_rename_updates_all_project_references_preserving_source_and_format(self):
        content = b'\x89PNG\x00\xff'
        library.save_file_template('assets/figure.png', content)
        (self.files / 'assets/figure.png').chmod(0o640)
        first = '# Keep this comment\n- file_template: "assets/figure.png"  # copy image\n'
        second = "- file: cover.png\n  template: 'assets/figure.png'\n- file: README\n  content: assets/figure.png\n"
        library.save_project_template('one', first)
        library.save_project_template('nested/two', second)
        (self.projects / 'one.yaml').chmod(0o640)
        library.load_project_template('one')  # Cache the pre-refactor source.
        self.assertTrue(library.rename_file_template('assets/figure.png', 'assets/renamed.png'))
        self.assertEqual(library.load_project_template('one'), first.replace('"assets/figure.png"', '"assets/renamed.png"'))
        self.assertEqual(library.load_project_template('nested/two'), second.replace("'assets/figure.png'", "'assets/renamed.png'"))
        self.assertEqual((self.files / 'assets/renamed.png').read_bytes(), content)
        self.assertEqual((self.files / 'assets/renamed.png').stat().st_mode & 0o777, 0o640)
        self.assertEqual((self.projects / 'one.yaml').stat().st_mode & 0o777, 0o640)
        self.assertFalse((self.files / 'assets/figure.png').exists())
        self.assert_no_recovery_files()

    def test_project_rename_updates_other_templates_and_the_moved_source(self):
        library.save_project_template('old', '# self reference\n- project_template: old\n')
        library.save_project_template('caller', '- project_template: old\n')
        self.assertTrue(library.rename_project_template('old', 'nested/new'))
        self.assertEqual(library.load_project_template('nested/new'), '# self reference\n- project_template: nested/new\n')
        self.assertEqual(library.load_project_template('caller'), '- project_template: nested/new\n')
        self.assertIsNone(library.load_project_template('old'))
        self.assert_no_recovery_files()

    def test_file_folder_rename_updates_descendant_files_and_folder_references(self):
        library.save_file_template('old/sub/item.txt', b'unchanged bytes')
        source = '- file_template: old/sub/item.txt\n- folder_template: old/sub\n- folder: output\n  template: old\n'
        library.save_project_template('caller', source)
        self.assertTrue(library.rename_file_template_folder('old', 'new'))
        self.assertEqual(library.load_project_template('caller'), source.replace(': old', ': new'))
        self.assertEqual((self.files / 'new/sub/item.txt').read_bytes(), b'unchanged bytes')
        self.assert_no_recovery_files()

    def test_project_folder_rename_updates_references_within_moved_subtree(self):
        library.save_project_template('old/first', '- project_template: old/sub/second\n')
        library.save_project_template('old/sub/second', '- file: example.txt\n')
        library.save_project_template('caller', '- project_template: old/first\n')
        self.assertTrue(library.rename_project_template_folder('old', 'new'))
        self.assertEqual(library.load_project_template('new/first'), '- project_template: new/sub/second\n')
        self.assertEqual(library.load_project_template('caller'), '- project_template: new/first\n')
        self.assertEqual(library.load_project_template('new/sub/second'), '- file: example.txt\n')
        self.assert_no_recovery_files()

    def test_file_moves_into_folder_and_back_update_references(self):
        library.save_file_template('item.txt', 'payload')
        library.create_file_template_folder('nested')
        library.save_project_template('caller', '- file_template: item.txt\n')
        self.assertEqual(library.move_file_template_to_folder('item.txt', 'nested'), 'nested/item.txt')
        self.assertEqual(library.load_project_template('caller'), '- file_template: nested/item.txt\n')
        self.assertEqual(library.move_file_template_out_of_folder('nested/item.txt'), 'item.txt')
        self.assertEqual(library.load_project_template('caller'), '- file_template: item.txt\n')

    def test_project_moves_into_folder_and_back_update_references(self):
        library.save_project_template('item', '- file: payload.txt\n')
        library.create_project_template_folder('nested')
        library.save_project_template('caller', '- project_template: item\n')
        self.assertEqual(library.move_project_template_to_folder('item', 'nested'), 'nested/item')
        self.assertEqual(library.load_project_template('caller'), '- project_template: nested/item\n')
        self.assertEqual(library.move_project_template_out_of_folder('nested/item'), 'item')
        self.assertEqual(library.load_project_template('caller'), '- project_template: item\n')

    def test_file_folder_moves_into_folder_and_root_update_references(self):
        library.save_file_template('assets/item.txt', 'payload')
        library.create_file_template_folder('nested')
        library.save_project_template('caller', '- folder_template: assets\n- file_template: assets/item.txt\n')
        self.assertEqual(library.move_file_template_folder('assets', 'nested'), 'nested/assets')
        self.assertEqual(library.load_project_template('caller'), '- folder_template: nested/assets\n- file_template: nested/assets/item.txt\n')
        self.assertEqual(library.move_file_template_folder('nested/assets', None), 'assets')
        self.assertEqual(library.load_project_template('caller'), '- folder_template: assets\n- file_template: assets/item.txt\n')

    def test_project_folder_moves_into_folder_and_root_update_references(self):
        library.save_project_template('group/item', '- file: payload.txt\n')
        library.create_project_template_folder('nested')
        library.save_project_template('caller', '- project_template: group/item\n')
        self.assertEqual(library.move_project_template_folder('group', 'nested'), 'nested/group')
        self.assertEqual(library.load_project_template('caller'), '- project_template: nested/group/item\n')
        self.assertEqual(library.move_project_template_folder('nested/group', None), 'group')
        self.assertEqual(library.load_project_template('caller'), '- project_template: group/item\n')

    def test_collision_does_not_rewrite_anything(self):
        library.save_file_template('old.txt', 'old')
        library.save_file_template('new.txt', 'new')
        source = '- file_template: old.txt\n'
        library.save_project_template('caller', source)
        self.assertFalse(library.rename_file_template('old.txt', 'new.txt'))
        self.assertEqual(library.load_project_template('caller'), source)
        self.assertEqual(library.get_file_template('old.txt'), 'old')
        self.assertEqual(library.get_file_template('new.txt'), 'new')
        self.assert_no_recovery_files()

    def test_malformed_referencing_project_aborts_before_renaming(self):
        library.save_file_template('old.txt', 'old')
        source = '- file_template: [old.txt\n'
        library.save_project_template('broken', source)
        with self.assertRaisesRegex(library.TemplateRefactorError, 'broken.yaml'):
            library.rename_file_template('old.txt', 'new.txt')
        self.assertEqual(library.load_project_template('broken'), source)
        self.assertTrue((self.files / 'old.txt').exists())
        self.assertFalse((self.files / 'new.txt').exists())
        self.assert_no_recovery_files()

    def seed_transaction(self):
        library.save_file_template('old.txt', 'source')
        source = '- file_template: old.txt\n'
        library.save_project_template('first', source)
        library.save_project_template('second', source)
        (self.projects / 'first.yaml').chmod(0o640)
        return source

    def assert_transaction_restored(self, source):
        self.assertEqual(library.load_project_template('first'), source)
        self.assertEqual(library.load_project_template('second'), source)
        self.assertEqual((self.projects / 'first.yaml').stat().st_mode & 0o777, 0o640)
        self.assertTrue((self.files / 'old.txt').exists())
        self.assertFalse((self.files / 'new.txt').exists())
        self.assert_no_recovery_files()

    def test_failed_staging_leaves_every_file_unchanged(self):
        source = self.seed_transaction()
        original_open = Path.open
        def failing_open(path, *args, **kwargs):
            if path.name == '1.updated':
                raise OSError('disk full')
            return original_open(path, *args, **kwargs)
        with patch.object(Path, 'open', failing_open), self.assertRaises(OSError):
            library.rename_file_template('old.txt', 'new.txt')
        self.assert_transaction_restored(source)

    def test_failed_second_replacement_rolls_back_first_replacement(self):
        source = self.seed_transaction()
        replace = library.os.replace
        def failing_replace(staged, target):
            if Path(staged).name == '1.updated':
                raise OSError('write denied')
            return replace(staged, target)
        with patch.object(library.os, 'replace', side_effect=failing_replace):
            with self.assertRaisesRegex(library.TemplateRefactorError, 'restored'):
                library.rename_file_template('old.txt', 'new.txt')
        self.assert_transaction_restored(source)

    def test_failed_source_move_rolls_back_all_references_and_created_parents(self):
        source = self.seed_transaction()
        with patch.object(Path, 'rename', side_effect=OSError('move denied')):
            with self.assertRaisesRegex(library.TemplateRefactorError, 'restored'):
                library.rename_file_template('old.txt', 'new/nested/name.txt')
        self.assert_transaction_restored(source)
        self.assertFalse((self.files / 'new').exists())

    def test_failed_rollback_preserves_recovery_files_and_reports_location(self):
        self.seed_transaction()
        replace = library.os.replace
        def failing_replace(staged, target):
            if Path(staged).name in ('1.updated', '0.original'):
                raise OSError('disk unavailable')
            return replace(staged, target)
        with patch.object(library.os, 'replace', side_effect=failing_replace):
            with self.assertRaisesRegex(library.TemplateRefactorError, 'Original copies are preserved') as raised:
                library.rename_file_template('old.txt', 'new.txt')
        recovery, = self.projects.glob('.makeproject-refactor-*')
        self.assertIn(str(recovery), str(raised.exception))
        record = json.loads((recovery / 'recovery.json').read_text())
        self.assertEqual((recovery / '0.original').read_text(), '- file_template: old.txt\n')
        self.assertEqual(record['source'], str(self.files / 'old.txt'))
        self.assertTrue((self.files / 'old.txt').exists())
        self.assertFalse((self.files / 'new.txt').exists())
        self.assertEqual(library.list_project_templates(), ['first', 'second'])

    def test_concurrent_edit_is_preserved_and_aborts_transaction(self):
        self.seed_transaction()
        read = Path.read_bytes
        changed = False
        def edit_after_read(path):
            nonlocal changed
            data = read(path)
            if path == self.projects / 'first.yaml' and not changed:
                changed = True
                path.write_text('- file: externally-edited.txt\n')
            return data
        with patch.object(Path, 'read_bytes', edit_after_read):
            with self.assertRaisesRegex(library.TemplateRefactorError, 'changed during'):
                library.rename_file_template('old.txt', 'new.txt')
        self.assertEqual(library.load_project_template('first'), '- file: externally-edited.txt\n')
        self.assertEqual(library.load_project_template('second'), '- file_template: old.txt\n')
        self.assertTrue((self.files / 'old.txt').exists())
        self.assertFalse((self.files / 'new.txt').exists())
        self.assert_no_recovery_files()
