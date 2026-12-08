"""Large binary libraries stay file-backed across editing, recovery and output."""
import base64
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from assets import AssetError, AssetStore, descriptor
from engine_adapter import preview
from service import LibraryService, ServiceError, generate


class AssetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='makeproject-assets-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / 'lab'
        self.service = LibraryService(self.root, self.base / 'production')
        self.addCleanup(self.service.close)
        self.snapshot = self.call('load', seed={
            'projects': {'Demo.yaml': '- folder: result\n  contents:\n    - file_template: media/large.pdf\n'},
            'files': {}, 'binaryFiles': {}, 'folders': ['media', 'nested'], 'projectFolders': [],
        })
        self.source = self.base / 'large.pdf'
        with self.source.open('wb') as stream:
            stream.write(b'%PDF-1.7\n')
            for _ in range(20):
                stream.write(b'\0' * (1024 * 1024))
        self.source_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()

    def call(self, action, **values):
        return self.service.handle({'version': 1, 'action': action, **values})

    def session(self, snapshot=None):
        snapshot = snapshot or self.snapshot
        return {'version': 1, 'dirty': False, 'baseRevision': snapshot['revision'],
                'state': {'workspace': deepcopy(snapshot['workspace']), 'settings': deepcopy(snapshot['settings']),
                          'project': 'Demo.yaml', 'file': 'media/large.pdf', 'title': 'Demo', 'tokens': {}}}

    def import_asset(self):
        result = self.call('manage', expectedRevision=self.snapshot['revision'], session=self.session(), operation={
            'kind': 'import_paths', 'collection': 'files', 'paths': [str(self.source)], 'targetFolder': 'media'})
        self.snapshot = result['snapshot']
        return self.snapshot['workspace']['binaryFiles']['media/large.pdf']

    def wait(self, job):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = self.call('output_status', jobId=job['jobId'])
            if result['state'] in ('review', 'complete', 'error', 'cancelled'):
                return result
            time.sleep(.01)
        self.fail('Output job timed out')

    def test_large_native_import_snapshot_session_restart_and_copy_preserve_bytes(self):
        value = self.import_asset()
        self.assertGreater(value['size'], 16 * 1024 * 1024)
        self.assertLess(len(json.dumps(self.snapshot)), 4000)
        self.assertEqual(hashlib.sha256(self.service.assets.resolve(value).read_bytes()).hexdigest(), self.source_hash)
        self.call('session', state=self.session())
        second = LibraryService(self.root, self.base / 'production')
        self.addCleanup(second.close)
        reopened = second.handle({'version': 1, 'action': 'load'})
        self.assertEqual(reopened['workspace'], self.snapshot['workspace'])
        self.assertEqual(reopened['session']['state']['workspace'], self.snapshot['workspace'])
        destination = self.base / 'copy'
        copied = self.call('configure_location', destination=str(destination), mode='copy',
                           expectedRevision=self.snapshot['revision'], session=self.session(), operationId='large-copy')
        self.assertEqual(copied['workspace']['binaryFiles']['media/large.pdf'], value)
        self.assertEqual(hashlib.sha256(AssetStore(destination).resolve(value).read_bytes()).hexdigest(), self.source_hash)
        self.assertTrue((self.root / 'library/files/media/large.pdf').exists())
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), self.source_hash)
        with self.assertRaisesRegex(ValueError, 'location changed'):
            second.handle({'version': 1, 'action': 'save', 'workspace': reopened['workspace'], 'expectedRevision': reopened['revision']})

    def test_chunk_upload_is_bounded_and_rejects_wrong_offset_or_incomplete_finish(self):
        upload = self.call('asset_upload_start', size=self.source.stat().st_size)
        with self.assertRaises(AssetError):
            self.call('asset_upload_finish', **upload)
        with self.source.open('rb') as stream:
            offset = 0
            for data in iter(lambda: stream.read(1024 * 1024), b''):
                result = self.call('asset_upload_chunk', **upload, offset=offset, data=base64.b64encode(data).decode())
                offset += len(data)
                self.assertEqual(result['offset'], offset)
        with self.assertRaises(AssetError):
            self.call('asset_upload_chunk', **upload, offset=0, data='AA==')
        value = self.call('asset_upload_finish', **upload)
        self.assertEqual(hashlib.sha256(self.service.assets.resolve(value).read_bytes()).hexdigest(), self.source_hash)
        result = self.call('manage', expectedRevision=self.snapshot['revision'], session=self.session(), operation={
            'kind': 'import_entries', 'collection': 'files', 'targetFolder': '',
            'entries': [{'kind': 'file', 'path': 'uploaded.pdf', 'asset': value}]})
        self.assertEqual(result['snapshot']['workspace']['binaryFiles']['uploaded.pdf'], value)

    def test_tampered_or_foreign_descriptor_never_overwrites_saved_library(self):
        value = self.import_asset()
        before = (self.root / 'library/files/media/large.pdf').read_bytes()
        forged = {'assetId': '0' * 32 + ':' + '0' * 64, 'size': 1}
        edited = deepcopy(self.snapshot['workspace'])
        edited['binaryFiles']['media/large.pdf'] = forged
        with self.assertRaises(AssetError):
            self.call('save', workspace=edited, expectedRevision=self.snapshot['revision'])
        blob = self.service.assets.resolve(value)
        blob.chmod(0o644)
        stamp = blob.stat().st_mtime_ns
        with blob.open('r+b') as stream:
            stream.write(b'CORRUPTED')
        os.utime(blob, ns=(stamp, stamp))
        with self.assertRaisesRegex(AssetError, 'integrity'):
            self.call('save', workspace=self.snapshot['workspace'], expectedRevision=self.snapshot['revision'])
        self.assertEqual((self.root / 'library/files/media/large.pdf').read_bytes(), before)

    def test_large_preview_and_output_use_descriptors_and_frozen_bytes(self):
        value = self.import_asset()
        request = {**self.snapshot['workspace'], 'revision': 1,
                   'yaml': self.snapshot['workspace']['projects']['Demo.yaml'], 'title': 'Demo', 'tokens': {},
                   'settings': self.snapshot['settings']}
        with patch.dict(os.environ, {'MAKEPROJECT_LAB_ASSET_ROOT': str(self.root)}):
            result = preview(request)
        self.assertNotIn('error', result)
        self.assertEqual(result['tree'][0]['children'][0]['asset'], value)
        self.assertLess(len(json.dumps(result)), 2000)
        output = self.base / 'output'
        output.mkdir()
        job = self.wait(self.call('generation_start', request=request, destination=str(output)))
        self.assertEqual(job['state'], 'review', job)
        # Both the import source and editable saved source may change after review.
        self.source.write_bytes(b'new source')
        (self.root / 'library/files/media/large.pdf').write_bytes(b'new live file')
        self.assertEqual(hashlib.sha256(self.service.assets.resolve(value).read_bytes()).hexdigest(), self.source_hash)
        done = self.wait(self.call('output_commit', jobId=job['jobId'], choices={}))
        self.assertEqual(done['state'], 'complete', done)
        self.assertEqual(hashlib.sha256((output / 'result/large.pdf').read_bytes()).hexdigest(), self.source_hash)

    def test_legacy_generation_and_raw_export_stream_large_assets(self):
        value = self.import_asset()
        request = {**self.snapshot['workspace'], 'yaml': '- file_template: media/large.pdf',
                   'title': '', 'tokens': {}, 'settings': self.snapshot['settings']}
        output = self.base / 'legacy'
        output.mkdir()
        generated = generate(request, str(output), self.root)
        self.assertEqual(generated['files'], ['large.pdf'])
        self.assertEqual(hashlib.sha256((output / 'large.pdf').read_bytes()).hexdigest(), self.source_hash)
        raw = self.base / 'raw'
        raw.mkdir()
        job = self.wait(self.call('export_start', workspace=self.snapshot['workspace'], collection='files',
                                 path='media', destination=str(raw)))
        self.assertEqual(job['state'], 'review', job)
        done = self.wait(self.call('output_commit', jobId=job['jobId'], choices={}))
        self.assertEqual(done['state'], 'complete', done)
        self.assertEqual(hashlib.sha256((raw / 'media/large.pdf').read_bytes()).hexdigest(), self.source_hash)

    def test_move_delete_and_restore_keep_asset_and_executable_mode(self):
        value = self.import_asset()
        original = deepcopy(self.snapshot['workspace'])
        (self.root / 'library/files/media/large.pdf').chmod(0o755)
        deleted = self.call('manage', expectedRevision=self.snapshot['revision'], session=self.session(), operation={
            'kind': 'delete', 'collection': 'files', 'path': 'media'})
        self.assertEqual(deleted['historyModes']['files/media/large.pdf'], 0o755)
        self.assertTrue(self.service.assets.resolve(value).exists())
        self.assertTrue(list((self.root / 'backups').glob('*/files/media/large.pdf')))
        fragment = {'files': {}, 'binaryFiles': original['binaryFiles'], 'folders': ['media']}
        restored = self.call('manage', expectedRevision=deleted['snapshot']['revision'], session=deleted['session'], operation={
            'kind': 'restore_deleted', 'collection': 'files', 'path': 'media', 'saved': fragment, 'draft': fragment,
            'modes': deleted['historyModes']})
        self.assertEqual(restored['snapshot']['workspace']['binaryFiles']['media/large.pdf'], value)
        self.assertEqual((self.root / 'library/files/media/large.pdf').stat().st_mode & 0o777, 0o755)
        moved = self.call('manage', expectedRevision=restored['snapshot']['revision'], session=restored['session'], operation={
            'kind': 'move', 'collection': 'files', 'path': 'media', 'destination': 'nested/media'})
        self.assertEqual(moved['snapshot']['workspace']['binaryFiles']['nested/media/large.pdf'], value)

    def test_update_quiescence_and_cheap_revision_detect_external_changes(self):
        self.import_asset()
        revision = self.call('revision')['revision']
        with patch.object(Path, 'open', side_effect=AssertionError('unchanged revision must use stat cache')):
            self.assertEqual(self.service._revision(), revision)
        live = self.root / 'library/files/media/large.pdf'
        with live.open('r+b') as stream:
            stream.write(b'changed')
        self.assertNotEqual(self.call('revision')['revision'], revision)
        self.assertTrue(self.call('prepare_update')['ready'])
        with self.assertRaisesRegex(ServiceError, 'preparing an update'):
            self.call('session', state=self.session())
        self.call('resume_update')
        self.call('session', state=self.session())

    def test_copy_failure_after_asset_publication_rolls_back_without_losing_sources(self):
        value = self.import_asset()
        original_replace = os.replace
        destination = self.base / 'failed-copy'
        def fail_after_assets(source, target):
            original_replace(source, target)
            if Path(source).name == 'next-assets':
                raise OSError('simulated post-publication failure')
        with patch('storage_locations.os.replace', side_effect=fail_after_assets):
            with self.assertRaisesRegex(OSError, 'simulated'):
                self.call('configure_location', destination=str(destination), mode='copy',
                          expectedRevision=self.snapshot['revision'], session=self.session(), operationId='copy-fault')
        restored = self.call('load')
        self.assertEqual(restored['root'], str(self.root))
        self.assertEqual(restored['workspace'], self.snapshot['workspace'])
        self.assertEqual(hashlib.sha256(self.service.assets.resolve(value).read_bytes()).hexdigest(), self.source_hash)
        self.assertFalse((destination / 'assets').exists())

    def test_legacy_session_upgrade_preserves_drafts_without_false_binary_differences(self):
        value = self.import_asset()
        session = self.session()
        session['state']['workspace']['binaryFiles']['media/large.pdf'] = base64.b64encode(self.source.read_bytes()).decode()
        session['state']['workspace']['files']['draft.txt'] = 'unsaved'
        session['dirty'] = True
        # Legacy state already on disk is upgraded without transporting its bytes.
        (self.root / 'session.json').write_text(json.dumps(session))
        loaded = self.call('load')
        self.assertEqual(loaded['session']['state']['workspace']['binaryFiles']['media/large.pdf'], value)
        self.assertEqual(loaded['session']['state']['workspace']['files']['draft.txt'], 'unsaved')
        self.assertLess(len(json.dumps(loaded)), 6000)

    def test_upload_symlink_tampering_and_pending_location_change_are_rejected(self):
        upload = self.call('asset_upload_start', size=1)
        with self.assertRaisesRegex(ValueError, 'binary imports'):
            self.call('configure_location', destination=str(self.base / 'copy'), mode='copy',
                      expectedRevision=self.snapshot['revision'], session=self.session(), operationId='busy-copy')
        path = self.service.assets._uploads[upload['uploadId']][0]
        outside = self.base / 'outside.txt'
        outside.write_text('preserved')
        path.unlink()
        path.symlink_to(outside)
        with self.assertRaisesRegex(AssetError, 'replaced'):
            self.call('asset_upload_chunk', **upload, offset=0, data='AA==')
        self.assertEqual(outside.read_text(), 'preserved')

    def test_binary_folder_generation_and_stale_preview_location(self):
        value = self.import_asset()
        request = {**self.snapshot['workspace'], 'revision': 1,
                   'yaml': '- folder: images\n  template: media\n', 'title': '', 'tokens': {}}
        with patch.dict(os.environ, {'MAKEPROJECT_LAB_ASSET_ROOT': str(self.root)}):
            result = preview(request)
        self.assertNotIn('error', result)
        self.assertEqual(result['tree'][0]['children'][0]['asset'], value)
        copied = self.call('configure_location', destination=str(self.base / 'copy'), mode='copy',
                           expectedRevision=self.snapshot['revision'], session=self.session(), operationId='route')
        with patch.dict(os.environ, {'MAKEPROJECT_LAB_DATA_DIR': str(self.root)}):
            os.environ.pop('MAKEPROJECT_LAB_ASSET_ROOT', None)
            stale = preview(request)
            self.assertIn('location changed', stale['error']['message'])
            result = preview({**request, 'expectedLocation': copied['location']['token']})
        self.assertNotIn('error', result)

    def test_update_refuses_pending_output_from_this_or_another_service(self):
        self.import_asset()
        output = self.base / 'output'
        output.mkdir()
        job = self.wait(self.call('export_start', workspace=self.snapshot['workspace'], collection='files',
                                 path='media', destination=str(output)))
        self.assertEqual(job['state'], 'review', job)
        second = LibraryService(self.root, self.base / 'production')
        self.addCleanup(second.close)
        for active in (self.service, second):
            with self.assertRaises(ServiceError) as caught:
                active.handle({'version': 1, 'action': 'prepare_update'})
            self.assertEqual(caught.exception.code, 'OUTPUT_BUSY')
        self.call('output_cancel', jobId=job['jobId'])
        self.assertTrue(self.call('prepare_update')['ready'])

    def test_utf8_character_crossing_binary_probe_boundary_stays_editable(self):
        text = 'a' * 8191 + 'é' + ' tail'
        source = self.base / 'boundary.typ'
        source.write_text(text)
        result = self.call('manage', expectedRevision=self.snapshot['revision'], session=self.session(), operation={
            'kind': 'import_paths', 'collection': 'files', 'paths': [str(source)], 'targetFolder': ''})
        self.assertEqual(result['snapshot']['workspace']['files']['boundary.typ'], text)
        self.assertEqual(self.call('load')['workspace']['files']['boundary.typ'], text)

    def test_binary_to_text_normalization_preserves_original_newline_bytes(self):
        original = b'first\r\nsecond\r\nthird\r'
        value = self.service.assets.from_bytes(original)
        result = self.call('manage', expectedRevision=self.snapshot['revision'], session=self.session(), operation={
            'kind': 'import_entries', 'collection': 'files', 'targetFolder': '',
            'entries': [{'kind': 'file', 'path': 'newlines.txt', 'asset': value}]})
        self.assertEqual(result['snapshot']['workspace']['files']['newlines.txt'].encode(), original)
        self.assertEqual((self.service.current / 'files/newlines.txt').read_bytes(), original)
        self.assertEqual(result['session']['state']['workspace'], result['snapshot']['workspace'])

    def test_descriptor_validation_and_symlink_store_are_rejected(self):
        for value in ({'assetId': '../escape', 'size': 1}, {'assetId': '0' * 32 + ':' + '0' * 64, 'size': True}):
            with self.assertRaises(AssetError):
                descriptor(value)
        outside = self.base / 'outside'
        outside.mkdir()
        (self.root / 'assets').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(AssetError, 'symbolic link'):
            self.service.assets.ingest(self.source)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
