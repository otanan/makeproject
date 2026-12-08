"""Library activation/recovery checks; every source and destination is disposable."""
import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import service
import storage_locations as locations
from service import LibraryService
from test_service import workspace


class LocationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='makeproject-location-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / 'bootstrap'
        self.production = self.base / 'production'
        self.service = LibraryService(self.root, self.production)
        self.addCleanup(self.service.close)
        self.snapshot = self.call('load', seed=workspace())

    def call(self, action, **values):
        return self.service.handle({'version': 1, 'action': action, **values})

    def session(self, snapshot=None, dirty=False):
        snapshot = snapshot or self.snapshot
        return {'version': 1, 'baseRevision': snapshot['revision'], 'dirty': dirty,
                'state': {'workspace': deepcopy(snapshot['workspace']), 'settings': deepcopy(snapshot['settings']),
                          'project': 'nested/Demo.yaml', 'file': 'nested/source.txt', 'title': 'My draft title',
                          'tokens': {'email': 'draft@example.test'}, 'projectDetails': {'nested/Demo.yaml': {'title': 'Draft'}},
                          'appearance': 'system', 'fontSize': 15, 'destination': '/tmp/output'}}

    def activate(self, destination=None, mode='copy', snapshot=None, session=None, operation='location-test', **extra):
        snapshot = snapshot or self.snapshot
        return self.call('configure_location', destination=str(destination or self.base / 'destination'), mode=mode,
                         expectedRevision=snapshot['revision'], expectedLocation=snapshot['location']['token'],
                         session=session or self.session(snapshot), operationId=operation, **extra)

    def existing(self, name='existing'):
        target = self.base / name
        other = LibraryService(target, self.production)
        self.addCleanup(other.close)
        snapshot = other.handle({'version': 1, 'action': 'load', 'seed': {'projects': {'Other.yaml': '- file: other.txt\n'},
            'files': {'other.txt': 'Another library'}, 'binaryFiles': {}, 'folders': [], 'projectFolders': []}})
        return target, other, snapshot

    def assert_code(self, code, callback):
        with self.assertRaises(ValueError) as caught:
            callback()
        self.assertEqual(getattr(caught.exception, 'code', None), code, str(caught.exception))

    def test_copy_carries_drafts_binary_empty_folders_permissions_and_backups(self):
        source = self.root / 'library/files/nested/source.txt'
        source.chmod(0o640)
        (self.root / 'library/imported-preferences.json').write_text('{"unknown": 123}')
        self.snapshot = self.call('load')
        backups = self.root / 'backups/old/library'
        backups.mkdir(parents=True)
        (backups / 'valuable.txt').write_text('previous data')
        draft = self.session(dirty=True)
        draft['state']['workspace']['files']['nested/source.txt'] = 'Unsaved latest keystrokes'
        before = locations.fingerprint(self.root / 'library')
        moved = self.activate(session=draft)
        target = Path(moved['root'])
        self.assertEqual(moved['workspace'], self.snapshot['workspace'])
        self.assertEqual(moved['session']['state'], draft['state'])
        self.assertTrue(moved['session']['dirty'])
        self.assertEqual(moved['session']['baseRevision'], moved['revision'])
        self.assertEqual(moved['session']['completedLocationId'], 'location-test')
        self.assertNotEqual(moved['revision'], self.snapshot['revision'])
        self.assertEqual(locations.fingerprint(self.root / 'library'), before)
        self.assertEqual(json.loads((self.root / 'session.json').read_text()), draft)
        self.assertEqual((target / 'backups/old/library/valuable.txt').read_text(), 'previous data')
        self.assertEqual((target / 'library/files/nested/source.txt').stat().st_mode & 0o777, 0o640)
        self.assertTrue((target / 'library/files/empty').is_dir())
        self.assertEqual((target / 'library/files/image.png').read_bytes(), base64.b64decode(workspace()['binaryFiles']['image.png']))
        self.assertEqual(json.loads((target / 'library/imported-preferences.json').read_text()), {'unknown': 123})
        reopened = LibraryService(self.root, self.production).handle({'version': 1, 'action': 'load'})
        self.assertEqual(reopened, {**moved, 'newlyCreated': False})
        self.assertFalse((target / locations.ROUTE).exists())
        self.assertFalse((self.root / locations.JOURNAL).exists())

    def test_old_host_cannot_autosave_or_save_into_new_root(self):
        other = LibraryService(self.root, self.production)
        other.handle({'version': 1, 'action': 'load'})
        moved = self.activate()
        for action, payload in [('session', {'state': self.session()}), ('save', {'workspace': workspace(), 'expectedRevision': self.snapshot['revision']}),
                                ('manage', {}), ('import_production', {}), ('generation_start', {}), ('export_start', {}), ('output_commit', {})]:
            with self.subTest(action=action):
                self.assert_code('LOCATION_CHANGED', lambda: other.handle({'version': 1, 'action': action, **payload}))
        self.assertEqual(other.handle({'version': 1, 'action': 'load'})['root'], moved['root'])
        self.assertEqual(json.loads((Path(moved['root']) / 'session.json').read_text())['completedLocationId'], 'location-test')

    def test_saved_updates_keep_activation_generation(self):
        moved = self.activate()
        updated = deepcopy(moved['workspace'])
        updated['files']['x.txt'] = 'new'
        saved = self.call('save', expectedLocation=moved['location']['token'], expectedRevision=moved['revision'], workspace=updated)
        metadata = json.loads((Path(moved['root']) / 'library/metadata.json').read_text())
        self.assertEqual(metadata['locationGeneration'], moved['location']['token'])
        self.assertEqual(saved['location'], moved['location'])

    def test_existing_library_restores_its_own_dirty_draft(self):
        target, other, snapshot = self.existing()
        target_draft = self.session(snapshot, dirty=True)
        target_draft['state']['workspace']['files']['other.txt'] = 'Unsaved target'
        target_draft['state']['title'] = 'Target details'
        other.handle({'version': 1, 'action': 'session', 'state': target_draft})
        moved = self.activate(target, mode='existing')
        self.assertEqual(moved['workspace'], snapshot['workspace'])
        self.assertEqual(moved['session']['state'], target_draft['state'])
        self.assertEqual(moved['session']['baseRevision'], moved['revision'])
        self.assertTrue(list((target / 'backups').glob('location-*-session.json')))

    def test_stale_target_draft_remains_a_conflict_with_operation_marker(self):
        target, other, snapshot = self.existing()
        draft = self.session(snapshot, dirty=True)
        draft['baseRevision'] = 'externally-changed'
        other.handle({'version': 1, 'action': 'session', 'state': draft})
        moved = self.activate(target, mode='existing')
        self.assertEqual(moved['session']['baseRevision'], 'externally-changed')
        self.assertEqual(moved['session']['completedLocationId'], 'location-test')

    def test_existing_without_session_does_not_apply_source_project_details(self):
        target, _, _ = self.existing()
        moved = self.activate(target, mode='existing')
        state = moved['session']['state']
        self.assertEqual(state['project'], 'Other.yaml')
        self.assertEqual(state['title'], '')
        self.assertEqual(state['tokens'], {})
        self.assertEqual(state['projectDetails'], {})
        self.assertEqual(state['appearance'], 'system')

    def test_existing_requires_saved_source_draft(self):
        target, _, _ = self.existing()
        draft = self.session(dirty=True)
        self.assert_code('UNSAVED_CHANGES', lambda: self.activate(target, mode='existing', session=draft))
        draft['dirty'] = False
        draft['state']['workspace']['files']['changed.txt'] = 'not saved'
        self.assert_code('UNSAVED_CHANGES', lambda: self.activate(target, mode='existing', session=draft))
        self.assertFalse((self.root / locations.ROUTE).exists())

    def test_missing_active_folder_is_not_recreated_and_can_recover(self):
        moved = self.activate()
        Path(moved['root']).rename(self.base / 'temporarily-unmounted')
        self.assert_code('LOCATION_UNAVAILABLE', lambda: self.call('load'))
        self.assertFalse(Path(moved['root']).exists())
        info = self.call('get_location')
        self.assertFalse(info['available'])
        target, _, expected = self.existing()
        switched = self.call('configure_location', destination=str(target), mode='existing', operationId='recovery', expectedLocation=info['token'])
        self.assertEqual(switched['workspace'], expected['workspace'])
        self.assertEqual(switched['session']['completedLocationId'], 'recovery')
        self.assertFalse(Path(moved['root']).exists())

    def test_missing_configured_library_subfolder_is_not_seeded(self):
        moved = self.activate()
        shutil.rmtree(Path(moved['root']) / 'library')
        self.assert_code('LOCATION_UNAVAILABLE', lambda: self.call('load', seed=workspace()))
        self.assertFalse((Path(moved['root']) / 'library').exists())

    def test_corrupt_active_library_can_switch_without_loading_old_data(self):
        moved = self.activate()
        (Path(moved['root']) / 'library/metadata.json').write_text('[1]')
        self.assert_code('INVALID_DATA', lambda: self.call('load'))
        target, _, expected = self.existing()
        switched = self.call('configure_location', destination=str(target), mode='existing', operationId='repair',
                             expectedLocation=moved['location']['token'])
        self.assertEqual(switched['workspace'], expected['workspace'])
        self.assertEqual((Path(moved['root']) / 'library/metadata.json').read_text(), '[1]')

    def test_stale_destination_session_is_never_silently_discarded(self):
        target, other, _ = self.existing()
        other.handle({'version': 1, 'action': 'session', 'state': {'unknown': 'preserve'}})
        self.assert_code('INVALID_DATA', lambda: self.activate(target, mode='existing'))
        self.assertEqual(json.loads((target / 'session.json').read_text()), {'unknown': 'preserve'})
        self.assertFalse((self.root / locations.ROUTE).exists())

    def test_protected_paths_and_nonempty_destinations(self):
        self.production.mkdir()
        custom = self.base / 'custom-original-templates'
        custom.mkdir()
        (self.production / 'preferences.yaml').write_text(f'file_templates_dir: {custom}\n')
        link = self.base / 'alias'
        link.symlink_to(custom, target_is_directory=True)
        for path in (custom, custom / 'child', self.production, self.base, self.root / 'nested', link,
                     self.base / 'CUSTOM-ORIGINAL-TEMPLATES'):
            with self.subTest(path=path):
                self.assert_code('UNSAFE_PATH', lambda: self.activate(path))
        occupied = self.base / 'occupied'
        occupied.mkdir()
        (occupied / 'personal.txt').write_text('keep')
        self.assert_code('NOT_EMPTY', lambda: self.activate(occupied))
        self.assertEqual((occupied / 'personal.txt').read_text(), 'keep')
        self.assert_code('INVALID_DATA', lambda: self.activate(occupied, mode='existing'))

    def test_malformed_original_preferences_do_not_block_existing_lab(self):
        moved = self.activate()
        self.production.mkdir()
        (self.production / 'preferences.yaml').write_text('[malformed:')
        self.assertEqual(self.call('load')['root'], moved['root'])
        self.assert_code('INVALID_DATA', lambda: self.activate(self.base / 'another', snapshot=moved))

    def test_symlink_in_payload_is_rejected_without_following(self):
        outside = self.base / 'personal.txt'
        outside.write_text('keep')
        (self.root / 'library/files/link.txt').symlink_to(outside)
        self.assert_code('UNSAFE_PATH', lambda: self.activate())
        self.assertEqual(outside.read_text(), 'keep')

    def test_file_mutation_during_copy_is_not_overwritten(self):
        target, _, _ = self.existing()
        copy = locations.copy_entry
        def mutate(source, destination):
            copy(source, destination)
            if source == target / 'library':
                (source / 'files/other.txt').write_text('External edit')
        with patch.object(locations, 'copy_entry', mutate):
            self.assert_code('CONFLICT', lambda: self.activate(target, mode='existing'))
        self.assertEqual((target / 'library/files/other.txt').read_text(), 'External edit')
        self.assertFalse((self.root / locations.ROUTE).exists())

    def test_corrupt_copy_is_detected(self):
        original = shutil.copy2
        def corrupt(source, destination, **kwargs):
            result = original(source, destination, **kwargs)
            if Path(destination).name == 'source.txt':
                Path(destination).write_text('corrupted in transit')
            return result
        with patch.object(shutil, 'copy2', corrupt):
            self.assert_code('COPY_FAILED', lambda: self.activate())
        self.assertFalse((self.root / locations.ROUTE).exists())

    def test_busy_job_in_another_host_blocks_activation(self):
        stage = self.root / '.output-busy'
        stage.mkdir()
        (stage / 'owner.json').write_text(json.dumps({'pid': os.getpid(), 'purpose': 'makeproject-output-snapshot-v1'}))
        self.assert_code('BUSY', lambda: self.activate())
        shutil.rmtree(stage)
        self.activate()

    def test_reveal_resolves_active_library_and_rejects_escape(self):
        moved = self.activate()
        self.assertEqual(self.call('resolve_library_path', collection='root')['path'], moved['root'])
        self.assertEqual(self.call('resolve_library_path', collection='files', path='nested/source.txt')['path'], str(Path(moved['root']) / 'library/files/nested/source.txt'))
        with self.assertRaises(ValueError):
            self.call('resolve_library_path', collection='files', path='../settings.json')
        self.assert_code('NOT_FOUND', lambda: self.call('resolve_library_path', collection='files', path='missing.txt'))

    def test_location_error_response_after_commit_is_recoverable(self):
        finish = self.service.locations._finish
        def lost_reply(journal):
            finish(journal)
            raise OSError('response lost')
        with patch.object(self.service.locations, '_finish', lost_reply):
            with self.assertRaises(OSError):
                self.activate()
        loaded = self.call('load')
        self.assertEqual(loaded['session']['completedLocationId'], 'location-test')
        self.assertTrue(loaded['location']['token'])

    def test_published_partial_copy_rolls_back_and_is_retryable(self):
        publish = self.service.locations._publish
        def fail(journal):
            publish(journal)
            raise OSError('before route commit')
        with patch.object(self.service.locations, '_publish', fail):
            with self.assertRaises(OSError):
                self.activate()
        self.assertEqual(self.call('load')['root'], str(self.root))
        destination = self.base / 'destination'
        self.assertFalse((destination / 'library').exists())
        self.assertFalse((self.root / locations.JOURNAL).exists())
        self.activate(destination)

    def test_existing_target_restored_after_partial_publish_failure(self):
        target, _, _ = self.existing()
        before = locations.fingerprint(target / 'library')
        replace = os.replace
        def fail(source, destination):
            if Path(source).name == 'next-session.json':
                raise OSError('failed session publication')
            return replace(source, destination)
        with patch.object(os, 'replace', fail):
            with self.assertRaises(OSError):
                self.activate(target, mode='existing')
        self.assertEqual(locations.fingerprint(target / 'library'), before)
        self.assertEqual(self.call('load')['root'], str(self.root))
        self.assertFalse((self.root / locations.JOURNAL).exists())

    def test_real_process_crash_recovery_for_each_publication_step(self):
        script = r'''
import json, os, sys
from pathlib import Path
from service import LibraryService
import storage_locations as locations
root, production, destination, session_path, crash_at = map(str, sys.argv[1:])
service = LibraryService(root, production)
snapshot = service.handle({'version':1, 'action':'load'})
replace = os.replace
count = 0
def crash(source, target):
    global count
    replace(source, target)
    if Path(source).name.startswith(('next-', 'library')) and '.location-' in str(source):
        count += 1
        if str(count) == crash_at:
            os._exit(77)
locations.os.replace = crash
write = locations.write_json
def after_route(path, value):
    write(path, value)
    if Path(path).name == locations.ROUTE and crash_at == 'route':
        os._exit(77)
locations.write_json = after_route
service.handle({'version':1, 'action':'configure_location', 'destination':destination, 'mode':'existing',
    'operationId':'crash-recovery', 'expectedRevision':snapshot['revision'], 'session':json.loads(Path(session_path).read_text())})
os._exit(0)
'''
        draft = self.base / 'draft.json'
        draft.write_text(json.dumps(self.session()))
        for step in ('1', '2', '3', 'route'):
            with self.subTest(step=step):
                target, _, expected = self.existing('crash-' + step)
                before = locations.fingerprint(target / 'library')
                run = subprocess.run([sys.executable, '-c', script, str(self.root), str(self.production), str(target), str(draft), step],
                                     capture_output=True, text=True)
                self.assertEqual(run.returncode, 77, run.stderr)
                restarted = LibraryService(self.root, self.production)
                actual = restarted.handle({'version': 1, 'action': 'load'})
                if step == 'route':
                    self.assertEqual(actual['root'], str(target))
                    self.assertEqual(actual['workspace'], expected['workspace'])
                    self.assertEqual(actual['session']['completedLocationId'], 'crash-recovery')
                else:
                    self.assertEqual(actual['root'], str(self.root))
                    self.assertEqual(locations.fingerprint(target / 'library'), before)
                self.assertFalse((self.root / locations.JOURNAL).exists())
                restarted.close()


if __name__ == '__main__':
    unittest.main()
