"""Production first-run migrations; all source and destination data is disposable."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

import legacy_migration as migration
from service import LibraryService, ServiceError
from test_service import workspace


class MigrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='makeproject-migration-test-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root, self.pyqt, self.lab = (self.base / name for name in ('new', 'pyqt', 'lab'))
        self.service = self.open()

    def open(self, **options):
        service = LibraryService(self.root, self.pyqt, lab_root=self.lab, migration_enabled=True, **options)
        self.addCleanup(service.close)
        return service

    def call(self, action, **values):
        return self.service.handle({'version': 1, 'action': action, **values})

    def candidate(self, name):
        return next(item for item in self.call('migration_status')['candidates'] if item['id'] == name)

    def migrate(self, name):
        return self.call('migrate_legacy', source=name, fingerprint=self.candidate(name)['fingerprint'])

    def original(self, custom=False, **preferences):
        self.pyqt.mkdir()
        projects = self.base / 'custom-projects' if custom else self.pyqt / 'project_templates'
        files = self.base / 'custom-files' if custom else self.pyqt / 'file_templates'
        tokens = self.base / 'custom-tokens.yaml' if custom else self.pyqt / 'custom_tokens.yaml'
        (projects / 'nested').mkdir(parents=True)
        (projects / 'empty').mkdir()
        (files / 'nested').mkdir(parents=True)
        (files / 'empty').mkdir()
        (projects / 'nested/Demo.yml').write_text('- file: output.txt\n  content: old\n')
        (files / 'nested/source.txt').write_text('Original template')
        (files / 'nested/source.txt').chmod(0o751)
        (files / 'image.png').write_bytes(b'\x89PNG\0\xff')
        tokens.write_text(yaml.safe_dump({'text': 'fixed', 'code': {'type': 'python', 'value': 'result = 3'}}))
        prefs = {'appearance_mode': 'dark', 'editor_font_size': 16, 'ui_font_size': 15,
                 'python_preamble': 'from datetime import datetime', 'last_template': 'nested/Demo',
                 'project_template_folders_expanded': {'nested': False},
                 'file_template_folders_expanded': {'empty': False}, 'unknown_setting': 'archive me', **preferences}
        if custom:
            prefs.update(project_templates_dir=str(projects), file_templates_dir=str(files), custom_tokens_path=str(tokens))
        (self.pyqt / 'preferences.yaml').write_text(yaml.safe_dump(prefs))
        return projects, files, tokens

    def existing_lab(self, dirty=False, routed=False):
        source = self.base / 'moved-lab' if routed else self.lab
        host = LibraryService(source, self.pyqt, lab_root=self.base / 'unrelated-lab', migration_enabled=False)
        self.addCleanup(host.close)
        snapshot = host.handle({'version': 1, 'action': 'load', 'seed': workspace()})
        state = {'workspace': deepcopy(snapshot['workspace']), 'settings': deepcopy(snapshot['settings']),
                 'appearance': 'system', 'project': 'nested/Demo.yaml', 'file': 'nested/source.txt',
                 'title': 'Latest title', 'fontSize': 18, 'projectDetails': {'nested/Demo.yaml': {'title': 'My title'}},
                 'tokens': {'email': 'someone@example.test'}, 'libraryCollapsed': True}
        if dirty:
            state['workspace']['files']['nested/source.txt'] = 'Latest unsaved edit'
            state['workspace']['binaryFiles']['draft.pdf'] = host.assets.from_bytes(b'%PDF-1.4\0draft')
        session = {'version': 1, 'baseRevision': snapshot['revision'], 'dirty': dirty, 'state': state}
        host.handle({'version': 1, 'action': 'session', 'state': session})
        (source / 'backups/older').mkdir(parents=True)
        (source / 'backups/older/original.txt').write_text('Previous saved bytes')
        if routed:
            self.lab.mkdir()
            (self.lab / 'library-location.json').write_text(json.dumps({'version': 1, 'token': 'a' * 32, 'root': str(source)}))
        return source, session

    def assert_code(self, code, callback):
        with self.assertRaises(ValueError) as caught:
            callback()
        self.assertEqual(getattr(caught.exception, 'code', None), code, str(caught.exception))

    def test_review_required_without_seeding_or_source_changes(self):
        self.original()
        before = migration.manifest(self.pyqt, ignore=set())
        status = self.call('migration_status')
        self.assertTrue(status['required'])
        self.assertEqual(status['recommended'], 'pyqt')
        self.assertEqual(status['destination'], str(self.root))
        self.assertEqual(status['candidates'][0]['projects'], 1)
        self.assertEqual(status['candidates'][0]['files'], 2)
        self.assertEqual(status['candidates'][0]['tokens'], 2)
        self.assert_code('MIGRATION_REQUIRED', lambda: self.call('load', seed=workspace()))
        self.assert_code('MIGRATION_REQUIRED', lambda: self.call('save', workspace=workspace(), expectedRevision=''))
        self.assertFalse((self.root / 'library').exists())
        self.assertEqual(migration.manifest(self.pyqt, ignore=set()), before)

    def test_custom_paths_binary_modes_empty_folders_and_preferences(self):
        projects, files, tokens = self.original(custom=True, project_generation_dir=str(self.base), python_interpreter_path='/missing/custom-python')
        originals = {path: migration.manifest(path, ignore=set()) for path in (self.pyqt, projects, files, tokens)}
        self.assertTrue(self.candidate('pyqt')['warnings'])
        result = self.migrate('pyqt')
        self.assertEqual(result['workspace']['files']['nested/source.txt'], 'Original template')
        self.assertEqual((self.root / 'library/files/nested/source.txt').stat().st_mode & 0o777, 0o751)
        self.assertEqual((self.root / 'library/files/image.png').read_bytes(), b'\x89PNG\0\xff')
        self.assertIn('empty', result['workspace']['folders'])
        self.assertIn('empty', result['workspace']['projectFolders'])
        self.assertEqual(result['settings']['python_preamble'], 'from datetime import datetime')
        self.assertEqual(result['settings']['python_interpreter'], '/missing/custom-python')
        self.assertEqual(result['settings']['custom_tokens']['text']['value'], 'fixed')
        self.assertEqual(result['uiPreferences']['appearance'], 'dark')
        self.assertEqual(result['uiPreferences']['defaultDestination'], str(self.base))
        self.assertEqual(result['session']['state']['project'], 'nested/Demo.yml')
        self.assertEqual(result['session']['state']['treeState']['projects'], ['nested'])
        self.assertEqual(result['session']['baseRevision'], result['revision'])
        self.assertFalse(result['session']['dirty'])
        self.assertEqual(json.loads((self.root / 'library/imported-preferences.json').read_text())['unknown_setting'], 'archive me')
        self.assertEqual(json.loads((self.root / 'migration.json').read_text())['source'], 'pyqt')
        self.assertTrue(list((self.root / 'backups').glob('migration-pyqt-*/preferences.yaml')))
        self.assertEqual({path: migration.manifest(path, ignore=set()) for path in originals}, originals)
        self.assertFalse(self.call('migration_status')['required'])

    def test_missing_custom_sources_report_actionable_error_and_do_not_seed(self):
        for key in ('project_templates_dir', 'file_templates_dir', 'custom_tokens_path'):
            with self.subTest(key=key):
                self.pyqt.mkdir(exist_ok=True)
                (self.pyqt / 'preferences.yaml').write_text(yaml.safe_dump({key: str(self.base / 'offline')}))
                candidate = self.candidate('pyqt')
                self.assertIn('offline', candidate['error'])
                self.assert_code('MIGRATION_REQUIRED', lambda: self.call('load', seed=workspace()))
                self.assert_code('MIGRATION_INVALID', lambda: self.migrate('pyqt'))
                self.assertFalse((self.root / 'library').exists())

    def test_legacy_file_templates_mapping_and_list(self):
        self.pyqt.mkdir()
        (self.pyqt / 'file_templates.yaml').write_text(yaml.safe_dump({'nested/old.txt': 'Old text', 'image.png': b'\x89PNG\0'}))
        self.assertEqual(self.candidate('pyqt')['files'], 2)
        result = self.migrate('pyqt')
        self.assertEqual(result['workspace']['files']['nested/old.txt'], 'Old text')
        self.assertEqual((self.root / 'library/files/image.png').read_bytes(), b'\x89PNG\0')
        (self.pyqt / 'file_templates.yaml').write_text(yaml.safe_dump([{'name': 'another.txt', 'content': 'List format'}]))
        parsed = self.service.migration._old_files(self.pyqt / 'file_templates.yaml')
        self.assertEqual(parsed, {'another.txt': 'List format'})

    def test_changed_source_requires_review_again(self):
        _, files, _ = self.original()
        fingerprint = self.candidate('pyqt')['fingerprint']
        (files / 'nested/source.txt').write_text('Changed since review')
        self.assert_code('CONFLICT', lambda: self.call('migrate_legacy', source='pyqt', fingerprint=fingerprint))
        self.assertFalse((self.root / 'library').exists())
        self.assertEqual(self.migrate('pyqt')['workspace']['files']['nested/source.txt'], 'Changed since review')

    def test_lab_recommended_and_preserves_dirty_session_assets_backups_and_route(self):
        self.original()
        source, session = self.existing_lab(dirty=True, routed=True)
        before = {path: migration.manifest(path, ignore=set()) for path in (source, self.lab, self.pyqt)}
        self.assertEqual(self.call('migration_status')['recommended'], 'lab')
        result = self.migrate('lab')
        self.assertEqual(result['session']['state'], session['state'])
        self.assertTrue(result['session']['dirty'])
        self.assertEqual(result['session']['baseRevision'], result['revision'])
        self.assertEqual(self.service.assets.resolve(result['session']['state']['workspace']['binaryFiles']['draft.pdf']).read_bytes(), b'%PDF-1.4\0draft')
        self.assertEqual((self.root / 'backups/older/original.txt').read_text(), 'Previous saved bytes')
        self.assertNotEqual(result['workspace']['files']['nested/source.txt'], 'Latest unsaved edit')
        self.assertEqual({path: migration.manifest(path, ignore=set()) for path in before}, before)

    def test_clean_lab_session_and_external_conflict_are_preserved(self):
        source, session = self.existing_lab()
        session['dirty'] = True
        session['baseRevision'] = 'older-external-revision'
        (source / 'session.json').write_text(json.dumps(session))
        result = self.migrate('lab')
        self.assertEqual(result['session']['baseRevision'], 'older-external-revision')
        self.assertEqual(result['session']['state'], session['state'])

    def test_clean_lab_preferences_survive_first_launch_and_restart(self):
        source, session = self.existing_lab()
        before = migration.manifest(source, ignore=set())
        result = self.migrate('lab')
        self.assertEqual(result['session']['state'], session['state'])
        self.assertFalse(result['session']['dirty'])
        self.assertEqual(result['session']['baseRevision'], result['revision'])
        self.service = self.open()
        restored = self.call('load', seed=workspace())
        self.assertEqual(restored['session'], result['session'])
        self.assertEqual(migration.manifest(source, ignore=set()), before)

    def test_production_library_cannot_move_over_lab_or_its_routed_source(self):
        source, _ = self.existing_lab(routed=True)
        self.migrate('lab')
        for path in (source, source / 'nested', self.lab):
            with self.subTest(path=path):
                self.assert_code('UNSAFE_PATH', lambda: self.service.locations._validate_destination(path, allow_missing=True))

    def test_migration_failure_before_publication_is_retryable(self):
        self.original()
        original = migration.copy_checked
        def fail(source, target, **options):
            if source.name == 'file_templates':
                raise OSError('disk full')
            return original(source, target, **options)
        with patch.object(migration, 'copy_checked', side_effect=fail), self.assertRaises(OSError):
            self.migrate('pyqt')
        self.assertFalse((self.root / 'library').exists())
        self.assertFalse(list(self.root.glob('.migration-stage-*')))
        self.assertTrue(self.migrate('pyqt')['imported'])

    def test_interrupted_publication_recovers_before_first_load(self):
        self.original()
        replace = migration.os.replace
        def fail(source, target):
            if Path(target) == self.root / 'library':
                raise OSError('interrupted before final publication')
            return replace(source, target)
        with patch.object(migration.os, 'replace', side_effect=fail), self.assertRaises(OSError):
            self.migrate('pyqt')
        self.assertTrue((self.root / '.migration.json').is_file())
        self.assertTrue((self.root / 'session.json').is_file())
        self.assertFalse((self.root / 'library').exists())
        self.service = self.open()
        restored = self.call('load', seed=workspace())
        self.assertIn('nested/Demo.yml', restored['workspace']['projects'])
        self.assertFalse((self.root / '.migration.json').exists())
        self.assertEqual(restored['session']['baseRevision'], restored['revision'])

    def test_source_change_during_copy_does_not_activate(self):
        _, files, _ = self.original()
        original = migration.copy_checked
        def change(source, target, **options):
            result = original(source, target, **options)
            if source == files:
                (files / 'nested/source.txt').write_text('Edited during migration')
            return result
        with patch.object(migration, 'copy_checked', side_effect=change):
            self.assert_code('CONFLICT', lambda: self.migrate('pyqt'))
        self.assertFalse((self.root / 'library').exists())
        self.assertEqual((files / 'nested/source.txt').read_text(), 'Edited during migration')

    def test_existing_modern_library_takes_precedence_without_source_scan(self):
        self.original()
        result = self.migrate('pyqt')
        with patch.object(self.service.migration, '_exists', side_effect=AssertionError('must not rescan')):
            self.assertFalse(self.call('migration_status')['required'])
            repeated = self.call('migrate_legacy', source='lab')
            self.assertTrue(repeated['alreadyInitialized'])
            self.assertEqual(repeated['revision'], result['revision'])

    def test_explicit_fresh_start_leaves_legacy_sources_unchanged(self):
        self.pyqt.mkdir()
        (self.pyqt / 'preferences.yaml').write_text('invalid: [')
        before = migration.manifest(self.pyqt)
        self.assertTrue(self.candidate('pyqt')['error'])
        fresh = self.call('migrate_legacy', source='fresh', seed=workspace())
        self.assertIn('nested/Demo.yaml', fresh['workspace']['projects'])
        self.assertFalse(fresh['imported'])
        self.assertEqual(migration.manifest(self.pyqt), before)

    def test_symbolic_links_and_non_yaml_project_files_block_copy(self):
        projects, files, _ = self.original()
        (files / 'linked.txt').symlink_to(files / 'nested/source.txt')
        self.assertIn('symbolic', self.candidate('pyqt')['error'])
        (files / 'linked.txt').unlink()
        (projects / 'unexpected.txt').write_text('Preserve this file')
        self.assertIn('unexpected.txt', self.candidate('pyqt')['error'])
        self.assertFalse((self.root / 'library').exists())

    def test_old_bundled_interpreter_uses_new_runtime(self):
        self.original(python_interpreter_path='/Applications/MakeProject.app/Contents/MacOS/MakeProject')
        self.assertIn('bundled Python', self.candidate('pyqt')['warnings'][0])
        self.assertEqual(self.migrate('pyqt')['settings']['python_interpreter'], '')

    def test_unavailable_output_preference_is_preserved_with_warning(self):
        destination = self.base / 'offline-output-volume'
        self.original(project_generation_dir=str(destination))
        self.assertTrue(any('output folder' in warning for warning in self.candidate('pyqt')['warnings']))
        result = self.migrate('pyqt')
        self.assertEqual(result['session']['state']['defaultDestination'], str(destination))

    def test_disabled_migration_never_inspects_live_or_legacy_sources(self):
        self.original()
        self.service.migration_enabled = False
        with patch.object(self.service.migration, '_exists', side_effect=AssertionError('must not scan')):
            self.assertFalse(self.call('migration_status')['required'])
            self.assertTrue(self.call('load', seed=workspace())['newlyCreated'])

    def test_partial_destination_is_not_overwritten(self):
        self.original()
        (self.root / 'session.json').write_text('{"valuable":"existing draft"}')
        before = (self.root / 'session.json').read_bytes()
        self.assert_code('CONFLICT', lambda: self.migrate('pyqt'))
        self.assertEqual((self.root / 'session.json').read_bytes(), before)

    def test_unfinished_lab_save_and_unsafe_recovery_journal_are_reported(self):
        source, _ = self.existing_lab()
        (source / '.transaction.json').write_text('{}')
        self.assertIn('unfinished save', self.candidate('lab')['error'])
        (self.root / '.migration.json').write_text(json.dumps({'version': 1, 'stage': '../escape', 'entries': {'library': 'a' * 64}}))
        self.assert_code('RECOVERY_REQUIRED', lambda: self.call('load'))


if __name__ == '__main__':
    unittest.main()
