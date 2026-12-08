"""Deletion undo restores only its subtree and preserves later work."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from service import LibraryService, portable_preferences


EMPTY = {'projects': {}, 'files': {}, 'binaryFiles': {}, 'folders': [], 'projectFolders': []}


class HistoryRestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='makeproject-history-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.production = self.base / 'original'
        self.service = LibraryService(self.base / 'lab', self.production)
        self.addCleanup(self.service.close)
        workspace = {**deepcopy(EMPTY), 'files': {'folder/a.txt': 'saved', 'other.txt': 'other saved'},
                     'projects': {'Group/Demo.yaml': '- file: demo.txt'},
                     'folders': ['folder', 'empty/nested'], 'projectFolders': ['Group']}
        self.snapshot = self.call('load', seed=workspace)
        self.session = {'version': 1, 'baseRevision': self.snapshot['revision'], 'dirty': False,
                        'state': {'workspace': deepcopy(self.snapshot['workspace']), 'settings': self.snapshot['settings'],
                                  'file': 'folder/a.txt', 'project': 'Group/Demo.yaml', 'title': 'My project',
                                  'tokens': {'author': 'Ada'}, 'projectDetails': {},
                                  'treeState': {'files': ['folder'], 'projects': ['Group'], 'preview': {'Group/Demo.yaml': ['images']}}}}

    def call(self, action, **values):
        return self.service.handle({'version': 1, 'action': action, **values})

    def manage(self, kind, collection='files', **operation):
        result = self.call('manage', expectedRevision=self.snapshot['revision'], session=self.session,
                           operation={'kind': kind, 'collection': collection, **operation})
        self.snapshot, self.session = result['snapshot'], result['session']
        return result

    def fragment(self, text='saved'):
        return {**deepcopy(EMPTY), 'files': {'folder/a.txt': text}, 'folders': ['folder']}

    def test_restore_distinct_saved_and_dirty_drafts_preserves_later_edits(self):
        self.session['state']['workspace']['files'].update({'folder/a.txt': 'unsaved a', 'other.txt': 'unsaved other'})
        self.session['dirty'] = True
        deleted = self.manage('delete', path='folder')
        self.assertEqual(deleted['session']['state']['workspace']['files']['other.txt'], 'unsaved other')
        self.manage('create_file', destination='later.txt', content='later saved')
        self.session['state']['workspace']['files']['later.txt'] = 'later draft'
        restored = self.manage('restore_deleted', path='folder', saved=self.fragment(),
                              draft=self.fragment('unsaved a'), selection='folder/a.txt')
        self.assertEqual(restored['snapshot']['workspace']['files'], {'folder/a.txt': 'saved', 'other.txt': 'other saved', 'later.txt': 'later saved'})
        self.assertEqual(restored['session']['state']['workspace']['files'], {'folder/a.txt': 'unsaved a', 'other.txt': 'unsaved other', 'later.txt': 'later draft'})
        self.assertTrue(restored['session']['dirty'])
        self.assertEqual(restored['session']['state']['file'], 'folder/a.txt')

    def test_draft_only_deletion_restores_without_saving_it(self):
        self.session['state']['workspace']['files']['draft.txt'] = 'never saved'
        self.session['dirty'] = True
        self.manage('delete', path='draft.txt')
        draft = {**deepcopy(EMPTY), 'files': {'draft.txt': 'never saved'}}
        self.manage('restore_deleted', path='draft.txt', saved=EMPTY, draft=draft)
        self.assertNotIn('draft.txt', self.snapshot['workspace']['files'])
        self.assertEqual(self.session['state']['workspace']['files']['draft.txt'], 'never saved')
        self.assertTrue(self.session['dirty'])

    def test_empty_folder_and_project_details_and_tree_state_return(self):
        self.manage('delete', path='empty')
        fragment = {**deepcopy(EMPTY), 'folders': ['empty', 'empty/nested']}
        self.manage('restore_deleted', path='empty', saved=fragment, draft=fragment,
                    treeState={'files': ['empty/nested', 'unrelated']})
        self.assertIn('empty/nested', self.snapshot['workspace']['folders'])
        self.assertEqual(self.session['state']['treeState']['files'], ['folder', 'empty/nested'])
        project = {**deepcopy(EMPTY), 'projects': {'Group/Demo.yaml': '- file: demo.txt'}, 'projectFolders': ['Group']}
        self.manage('delete', 'projects', path='Group')
        self.manage('restore_deleted', 'projects', path='Group', saved=project, draft=project,
                    selection='Group/Demo.yaml', projectDetails={'Group/Demo.yaml': {'title': 'Restored title', 'tokens': {'venue': 'Conference'}}},
                    treeState={'projects': ['Group'], 'preview': {'Group/Demo.yaml': ['figures']}})
        self.assertEqual(self.session['state']['title'], 'Restored title')
        self.assertEqual(self.session['state']['tokens'], {'venue': 'Conference'})
        self.assertEqual(self.session['state']['treeState']['preview']['Group/Demo.yaml'], ['figures'])

    def test_executable_modes_and_completion_marker_survive_lost_response(self):
        (self.service.current / 'files/folder/a.txt').chmod(0o755)
        deleted = self.manage('delete', path='folder')
        self.assertEqual(deleted['historyModes']['files/folder/a.txt'], 0o755)
        self.assertEqual(self.call('load')['session']['completedHistoryModes'], deleted['historyModes'])
        self.session['managementId'] = 'restore-once'
        real_snapshot = self.service._snapshot
        calls = [0]
        def lost_reply():
            calls[0] += 1
            if calls[0] == 2:
                raise OSError('simulated lost reply')
            return real_snapshot()
        with patch.object(self.service, '_snapshot', side_effect=lost_reply):
            with self.assertRaisesRegex(OSError, 'lost reply'):
                self.manage('restore_deleted', path='folder', saved=self.fragment(), draft=self.fragment(), modes=deleted['historyModes'])
        recovered = self.call('load')
        self.assertEqual(recovered['session']['completedManagementId'], 'restore-once')
        self.assertEqual(recovered['session']['baseRevision'], recovered['revision'])
        self.assertEqual((self.service.current / 'files/folder/a.txt').stat().st_mode & 0o777, 0o755)
        self.assertGreaterEqual(len(list((self.service.root / 'backups').iterdir())), 2)

    def test_collision_and_stale_session_refuse_without_replacing_later_work(self):
        self.manage('delete', path='folder')
        stale_session = deepcopy(self.session)
        self.manage('create_file', destination='folder/a.txt', content='new owner')
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.manage('restore_deleted', path='folder', saved=self.fragment(), draft=self.fragment())
        self.assertEqual((self.service.current / 'files/folder/a.txt').read_text(), 'new owner')
        self.session = stale_session
        with self.assertRaisesRegex(ValueError, 'changed|Reload|older'):
            self.manage('restore_deleted', path='folder', saved=self.fragment(), draft=self.fragment())

    def test_invalid_fragments_cannot_restore_unrelated_or_escaped_paths(self):
        self.manage('delete', path='folder')
        before = self.snapshot['revision']
        cases = [
            {**self.fragment(), 'files': {'other.txt': 'overwrite'}},
            {**self.fragment(), 'files': {'folder/../../outside': 'escape'}},
            {**self.fragment(), 'projects': {'folder/Other.yaml': '- bad'}},
            {**self.fragment(), 'files': ['folder/a.txt']},
        ]
        for fragment in cases:
            with self.subTest(fragment=fragment), self.assertRaises(ValueError):
                self.manage('restore_deleted', path='folder', saved=fragment, draft=self.fragment())
        self.assertEqual(self.call('revision')['revision'], before)
        self.assertEqual((self.service.current / 'files/other.txt').read_text(), 'other saved')

    def test_malformed_optional_ui_state_is_normalized_during_restore(self):
        self.manage('delete', path='folder')
        self.session['state']['treeState'] = None
        self.manage('restore_deleted', path='folder', saved=self.fragment(), draft=self.fragment(), treeState={'files': ['folder']})
        self.assertEqual(self.session['state']['treeState']['files'], ['folder'])

    def test_original_ui_preferences_are_portable_and_only_returned_for_explicit_import(self):
        (self.production / 'project_templates').mkdir(parents=True)
        (self.production / 'file_templates').mkdir()
        (self.production / 'project_templates/Imported.yaml').write_text('- file: imported.txt')
        prefs = {'appearance_mode': 'system', 'dark_mode': True, 'editor_font_size': 36, 'ui_font_size': 8,
                 'project_generation_dir': str(self.base), 'window_geometry': 'not portable',
                 'main_splitter_sizes': [1, 2, 3]}
        original = json.dumps(prefs)
        (self.production / 'preferences.yaml').write_text(original)
        result = self.call('import_production')
        self.assertEqual(result['uiPreferences'], {'appearance': 'system', 'fontSize': 36, 'uiFontSize': 8, 'defaultDestination': str(self.base)})
        self.assertNotIn('uiPreferences', self.call('load'))
        self.assertEqual((self.production / 'preferences.yaml').read_text(), original)
        archived = json.loads((self.service.current / 'imported-preferences.json').read_text())
        self.assertEqual(archived['window_geometry'], 'not portable')

    def test_portable_preference_fallbacks_match_original_defaults(self):
        for legacy, expected in ((True, 'dark'), (False, 'light'), ('true', 'system')):
            result = portable_preferences({'appearance_mode': 'invalid', 'dark_mode': legacy,
                                           'editor_font_size': True, 'ui_font_size': 99,
                                           'project_generation_dir': '../relative'})
            self.assertEqual(result, {'appearance': expected, 'fontSize': 12, 'uiFontSize': 12,
                                     'defaultDestination': str(Path.home())})


if __name__ == '__main__':
    unittest.main()
