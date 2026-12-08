"""Standalone file-template generation exercises the real bounded renderer."""
import base64
from pathlib import Path
import tempfile
import time
import unittest

from engine_adapter import preview
from output_jobs import OutputJobs
from service import LibraryService


def snapshot():
    return {
        'revision': 1,
        'yaml': '# ---\n# fields:\n#   - token: venue\n#     default: Conference\n# ---\n- invalid-project-body: [\n',
        'title': 'My talk', 'tokens': {},
        'files': {
            'unused/source.typ': 'Name: {mp:filename}\nTitle: {mp:title}\nVenue: {mp:venue}\nAnswer: { mp.py: twice(3) }\nGlobal: {mp:institution}',
            'unrelated.txt': '{mp.py: raise RuntimeError("must never run")}',
        },
        'projects': {'Broken.yaml': '- file: [\n'},
        'binaryFiles': {'images/source.png': base64.b64encode(b'\x89PNG\0\xff{mp.py: 1 / 0}').decode()},
        'settings': {'python_preamble': 'def twice(value):\n    return value * 2\n',
                     'python_interpreter': '', 'custom_tokens': {'institution': {'type': 'text', 'value': 'University'}}},
    }


class StandaloneGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='makeproject-standalone-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / 'library'
        self.root.mkdir()
        self.destination = self.base / 'output'
        self.destination.mkdir()
        self.jobs = OutputJobs(self.root)
        self.addCleanup(self.jobs.close)

    def wait(self, job, states=('review', 'complete', 'cancelled', 'error'), timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.jobs.status(job['jobId'])
            if state['state'] in states:
                return state
            time.sleep(.005)
        self.fail(f'Timed out: {state}')

    def start(self, path='unused/source.typ', name='Renamed talk.typ', source=None):
        return self.wait(self.jobs.start({'request': source or snapshot(), 'fileTemplate': {'path': path, 'outputName': name},
                                         'destination': str(self.destination)}))

    def commit(self, job, choices=None):
        return self.wait(self.jobs.commit(job['jobId'], choices or {}), ('complete', 'cancelled', 'error'))

    def test_unused_file_renders_with_actual_filename_details_defaults_and_preamble(self):
        job = self.start()
        self.assertEqual(job['state'], 'review', job)
        self.assertEqual(list(self.destination.iterdir()), [])
        done = self.commit(job)
        self.assertEqual(done['state'], 'complete', done)
        self.assertEqual(done['files'], ['Renamed talk.typ'])
        self.assertEqual((self.destination / 'Renamed talk.typ').read_text(),
                         'Name: Renamed talk.typ\nTitle: My talk\nVenue: Conference\nAnswer: 6\nGlobal: University')
        self.assertFalse((self.destination / 'unrelated.txt').exists())

    def test_entered_details_override_defaults_and_custom_python_tokens_are_evaluated(self):
        request = snapshot()
        request['tokens']['venue'] = 'Workshop'
        request['settings']['custom_tokens']['institution'] = {'type': 'python', 'value': "context['title'].upper()"}
        done = self.commit(self.start(source=request))
        self.assertEqual(done['state'], 'complete', done)
        text = (self.destination / 'Renamed talk.typ').read_text()
        self.assertIn('Venue: Workshop', text)
        self.assertIn('Global: MY TALK', text)

    def test_cleared_details_restore_default_for_preview_project_and_standalone(self):
        for blank in ('', '   '):
            request = snapshot()
            request['yaml'] = request['yaml'].replace('- invalid-project-body: [', '- file_template: unused/source.typ')
            request['tokens']['venue'] = blank
            for strict, standalone in ((False, False), (True, False), (True, True)):
                with self.subTest(blank=repr(blank), strict=strict, standalone=standalone):
                    rendered_request = {**request}
                    if standalone:
                        rendered_request['fileTemplate'] = {'path': 'unused/source.typ', 'outputName': 'standalone.typ'}
                    result = preview(rendered_request, strict=strict)
                    self.assertNotIn('error', result)
                    self.assertIn('Venue: Conference', result['tree'][0]['content'])

    def test_binary_templates_copy_unchanged_without_python_evaluation(self):
        job = self.start('images/source.png', 'renamed.png')
        self.assertEqual(self.commit(job)['state'], 'complete')
        self.assertEqual((self.destination / 'renamed.png').read_bytes(), base64.b64decode(snapshot()['binaryFiles']['images/source.png']))

    def test_unknown_binary_extension_with_utf8_python_spelling_is_not_executed(self):
        request = snapshot()
        data = b'{mp.py: 1 / 0}'
        request['binaryFiles']['blob.dat'] = base64.b64encode(data).decode()
        job = self.start('blob.dat', 'result.dat', request)
        done = self.commit(job)
        self.assertEqual(done['state'], 'complete', done)
        self.assertEqual((self.destination / 'result.dat').read_bytes(), data)

    def test_user_filename_is_literal_even_when_it_contains_template_token_spelling(self):
        name = '{mp.py 2+3}.typ'
        job = self.start(name=name)
        self.assertEqual(self.commit(job)['state'], 'complete')
        self.assertIn(f'Name: {name}', (self.destination / name).read_text())

    def test_open_source_snapshot_is_frozen_before_a_later_edit(self):
        request = snapshot()
        self.jobs.start({'request': request, 'fileTemplate': {'path': 'unused/source.typ', 'outputName': 'frozen.typ'},
                         'destination': str(self.destination)})
        request['files']['unused/source.typ'] = 'Changed after Generate'
        job = self.wait({'jobId': next(iter(self.jobs.jobs))})
        self.assertEqual(self.commit(job)['state'], 'complete')
        self.assertIn('Name: frozen.typ', (self.destination / 'frozen.typ').read_text())

    def test_conflict_review_keep_both_and_skip_preserve_existing_file(self):
        target = self.destination / 'Renamed talk.typ'
        target.write_text('Original')
        job = self.start()
        self.assertEqual(job['state'], 'review', job)
        self.assertEqual(job['conflicts'][0]['path'], target.name)
        done = self.commit(job, {target.name: 'keep-both'})
        self.assertEqual(done['state'], 'complete', done)
        self.assertEqual(target.read_text(), 'Original')
        self.assertEqual(len(done['files']), 1)
        self.assertNotEqual(done['files'][0], target.name)
        # Output is frozen before conflict decisions, matching full-project generation.
        self.assertIn('Name: Renamed talk.typ', (self.destination / done['files'][0]).read_text())
        skipped = self.commit(self.start(), {target.name: 'skip'})
        self.assertEqual(skipped['state'], 'complete', skipped)
        self.assertEqual(target.read_text(), 'Original')

    def test_errors_link_to_selected_source_file_and_line(self):
        request = snapshot()
        request['files']['unused/source.typ'] = 'First line\n{mp.py: 1 / 0}'
        failed = self.start(source=request)
        self.assertEqual(failed['state'], 'error', failed)
        self.assertEqual(failed['error']['template_name'], 'unused/source.typ')
        self.assertEqual(failed['error']['template_line'], 2)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_path_escape_and_missing_source_never_publish(self):
        for path, name in [('unused/source.typ', '../escape.txt'), ('unused/source.typ', 'nested/result.txt'),
                           ('../private.txt', 'result.txt'), ('missing.txt', 'result.txt')]:
            with self.subTest(path=path, name=name):
                failed = self.start(path, name)
                self.assertEqual(failed['state'], 'error', failed)
                self.assertEqual(list(self.destination.iterdir()), [])

    def test_cancel_stops_a_running_snippet_without_publishing(self):
        request = snapshot()
        request['files']['unused/source.typ'] = "{mp.py: __import__('time').sleep(20)}"
        job = self.jobs.start({'request': request, 'fileTemplate': {'path': 'unused/source.typ', 'outputName': 'slow.typ'},
                               'destination': str(self.destination)})
        time.sleep(.1)
        done = self.wait(self.jobs.cancel(job['jobId']), ('cancelled', 'error'))
        self.assertEqual(done['state'], 'cancelled', done)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_service_routes_selection_through_existing_generation_action(self):
        service = LibraryService(self.base / 'bootstrap', self.base / 'production')
        self.addCleanup(service.close)
        loaded = service.handle({'version': 1, 'action': 'load'})
        job = service.handle({'version': 1, 'action': 'generation_start', 'request': snapshot(),
                              'fileTemplate': {'path': 'unused/source.typ', 'outputName': 'service.typ'},
                              'destination': str(self.destination)})
        deadline = time.monotonic() + 5
        while job['state'] == 'rendering' and time.monotonic() < deadline:
            time.sleep(.005)
            job = service.handle({'version': 1, 'action': 'output_status', 'jobId': job['jobId']})
        self.assertEqual(job['state'], 'review', job)
        self.assertEqual(service.handle({'version': 1, 'action': 'load'})['revision'], loaded['revision'])
        service.handle({'version': 1, 'action': 'output_cancel', 'jobId': job['jobId']})


if __name__ == '__main__':
    unittest.main()
