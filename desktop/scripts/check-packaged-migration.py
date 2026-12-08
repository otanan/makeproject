"""Exercise an exact packaged worker with isolated fixtures, without any GUI.

Usage: .venv/bin/python desktop/scripts/check-packaged-migration.py /absolute/worker/path
       --report _AI/prod/packaged-migration.json
All durable/source roots are temporary. HOME and actual app libraries are untouched.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import selectors
import subprocess
import tempfile
import time


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, bytes):
        path.write_bytes(value)
    else:
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')


def digest(root):
    """Contents and permissions; reading never normalizes the source library."""
    paths = [root, *sorted(root.rglob('*'))] if root.exists() else []
    return {str(path.relative_to(root)): {
        'mode': path.stat().st_mode & 0o777,
        'sha256': hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None,
    } for path in paths}


class Worker:
    def __init__(self, executable, destination, pyqt, lab, enabled=True):
        env = dict(os.environ)
        env.pop('MAKEPROJECT_LAB_DATA_DIR', None)
        env.update(MAKEPROJECT_LIBRARY_DIR=str(destination), MAKEPROJECT_PYQT_SOURCE_DIR=str(pyqt),
                   MAKEPROJECT_LAB_SOURCE_DIR=str(lab), MAKEPROJECT_MIGRATION_ENABLED='1' if enabled else '0')
        self.process = subprocess.Popen([str(executable), '--service'], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True)

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise AssertionError('Packaged worker failed to shut down')
        error = self.process.stderr.read()
        assert self.process.returncode == 0, error
        self.process.stdout.close()
        self.process.stderr.close()

    def raw(self, action, **values):
        self.process.stdin.write(json.dumps({'version': 1, 'action': action, **values}) + '\n')
        self.process.stdin.flush()
        selector = selectors.DefaultSelector()
        try:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            assert selector.select(30), 'Packaged migration response timed out'
            line = self.process.stdout.readline()
            assert line, 'Packaged worker stopped without a response'
            return json.loads(line)
        finally:
            selector.close()

    def call(self, action, **values):
        response = self.raw(action, **values)
        assert response.get('ok'), response
        return response['data']

    def error(self, code, action, **values):
        response = self.raw(action, **values)
        assert not response.get('ok') and response.get('error', {}).get('code') == code, response


def run(executable):
    passed = []
    seed = {'projects': {'Demo.yaml': '- file: result.txt\n  content: Example\n'},
            'files': {'source.txt': 'Example'}, 'binaryFiles': {}, 'folders': [], 'projectFolders': []}
    with tempfile.TemporaryDirectory(prefix='makeproject-packaged-migration-') as temporary:
        root = Path(temporary).resolve()
        original, lab, target = (root / name for name in ('pyqt', 'lab', 'production'))
        projects, files, tokens = (root / name for name in ('custom-projects', 'custom-files', 'tokens.yaml'))
        write(projects / 'nested/Previous.yml', '- file: result.txt\n  content: Original\n')
        write(files / 'preamble/source.txt', 'Original custom path template')
        (files / 'preamble/source.txt').chmod(0o751)
        write(files / 'image.png', b'\x89PNG\0\xff')
        (files / 'empty').mkdir()
        write(tokens, {'signature': 'Ada', 'computed': {'type': 'python', 'value': 'result = 4'}})
        write(original / 'preferences.yaml', {
            'project_templates_dir': str(projects), 'file_templates_dir': str(files),
            'custom_tokens_path': str(tokens), 'python_preamble': 'import math',
            'python_interpreter_path': '/Applications/MakeProject.app/Contents/MacOS/MakeProject',
            'project_generation_dir': str(root / 'offline-output'),
            'appearance_mode': 'dark', 'editor_font_size': 17, 'ui_font_size': 15,
            'last_template': 'nested/Previous', 'unknown_setting': 'preserve',
        })
        before = {str(path): digest(path) for path in (original, projects, files, tokens)}
        with Worker(executable, target, original, lab) as worker:
            status = worker.call('migration_status')
            assert status['required'] and status['recommended'] == 'pyqt'
            candidate = status['candidates'][0]
            assert (candidate['projects'], candidate['files'], candidate['tokens']) == (1, 2, 2)
            worker.error('MIGRATION_REQUIRED', 'load', seed=seed)
            assert not (target / 'library').exists()
            worker.error('CONFLICT', 'migrate_legacy', source='pyqt', fingerprint='stale-review')
            result = worker.call('migrate_legacy', source='pyqt', fingerprint=candidate['fingerprint'])
            assert result['settings']['python_preamble'] == 'import math'
            assert result['settings']['python_interpreter'] == ''
            assert result['session']['state']['appearance'] == 'dark'
            assert result['session']['state']['fontSize'] == 17
            assert result['session']['state']['defaultDestination'] == str(root / 'offline-output')
            assert result['session']['state']['project'] == 'nested/Previous.yml'
            assert (target / 'library/files/image.png').read_bytes() == b'\x89PNG\0\xff'
            assert (target / 'library/files/preamble/source.txt').stat().st_mode & 0o777 == 0o751
            assert 'empty' in result['workspace']['folders']
            assert json.loads((target / 'migration.json').read_text())['source'] == 'pyqt'
            assert result['session']['baseRevision'] == result['revision']
            assert not worker.call('migration_status')['required']
            saved = deepcopy(result['workspace'])
            saved['files']['preamble/source.txt'] = 'Production edit'
            worker.call('save', workspace=saved, settings=result['settings'], expectedRevision=result['revision'])
        assert {str(path): digest(path) for path in (original, projects, files, tokens)} == before
        passed.extend(['review-before-seed', 'stale-fingerprint-rejected', 'pyqt-custom-paths-settings-binary-modes-copy', 'source-trees-unchanged'])
        with Worker(executable, target, original, lab) as worker:
            assert worker.call('migration_status')['candidates'] == []
            restarted = worker.call('load', seed=seed)
            assert restarted['workspace']['files']['preamble/source.txt'] == 'Production edit'
            assert worker.call('migrate_legacy', source='pyqt')['alreadyInitialized']
        passed.append('restart-and-existing-library-precedence')

        # Prepare a Lab fixture through the same packaged service, with migration
        # disabled and an unrelated protected source root. Its draft remains dirty.
        with Worker(executable, lab, original, root / 'unused-lab-source', enabled=False) as worker:
            snapshot = worker.call('load', seed=seed)
            draft = {'version': 1, 'dirty': True, 'baseRevision': snapshot['revision'], 'state': {
                'workspace': deepcopy(snapshot['workspace']), 'settings': snapshot['settings'],
                'appearance': 'system', 'fontSize': 19, 'uiFontSize': 16, 'resourcesCollapsed': True,
                'project': 'Demo.yaml', 'file': 'source.txt', 'title': 'Latest Lab title',
                'tokens': {'venue': 'Latest'}, 'projectDetails': {'Demo.yaml': {'title': 'Latest', 'tokens': {}}},
            }}
            draft['state']['workspace']['files']['source.txt'] = 'Unsaved Lab edit'
            worker.call('session', state=draft)
        write(lab / 'backups/older/source.txt', 'Earlier version')
        lab_before = digest(lab)
        lab_target = root / 'from-lab'
        with Worker(executable, lab_target, original, lab) as worker:
            status = worker.call('migration_status')
            assert status['recommended'] == 'lab' and len(status['candidates']) == 2
            candidate = next(value for value in status['candidates'] if value['id'] == 'lab')
            migrated = worker.call('migrate_legacy', source='lab', fingerprint=candidate['fingerprint'])
            assert migrated['session']['state'] == draft['state']
            assert migrated['session']['dirty']
            assert migrated['session']['baseRevision'] == migrated['revision']
            assert (lab_target / 'backups/older/source.txt').read_text() == 'Earlier version'
        assert digest(lab) == lab_before
        passed.append('lab-recommended-draft-ui-and-backup-copy')

        # Missing explicitly configured originals must never become examples.
        missing_source = root / 'missing-source'
        write(missing_source / 'preferences.yaml', {'file_templates_dir': str(root / 'offline-volume')})
        with Worker(executable, root / 'missing-destination', missing_source, root / 'absent-lab') as worker:
            status = worker.call('migration_status')
            assert status['required'] and 'offline-volume' in status['candidates'][0]['error']
            worker.error('MIGRATION_REQUIRED', 'load', seed=seed)
            fresh = worker.call('migrate_legacy', source='fresh', seed=seed)
            assert not fresh['imported'] and fresh['workspace']['projects'] == seed['projects']
        passed.append('missing-source-error-and-explicit-fresh-choice')

        old_source = root / 'old-format'
        write(old_source / 'file_templates.yaml', [{'name': 'folder/old.txt', 'content': 'Legacy YAML container'}])
        with Worker(executable, root / 'old-format-destination', old_source, root / 'absent-lab') as worker:
            candidate = worker.call('migration_status')['candidates'][0]
            migrated = worker.call('migrate_legacy', source='pyqt', fingerprint=candidate['fingerprint'])
            assert migrated['workspace']['files']['folder/old.txt'] == 'Legacy YAML container'
        passed.append('old-yaml-file-container')
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('worker', type=Path)
    parser.add_argument('--report', type=Path, default=Path(__file__).resolve().parents[2] / '_AI/prod/packaged-migration.json')
    args = parser.parse_args()
    executable = args.worker.resolve(strict=True)
    assert executable.is_file(), executable
    started = time.monotonic()
    report = {'worker': str(executable), 'workerSha256': hashlib.sha256(executable.read_bytes()).hexdigest(),
              'sourceLibraries': 'disposable fixtures only', 'guiLaunched': False}
    try:
        report.update(passed=run(executable), success=True)
    except Exception as error:
        report.update(success=False, error=str(error))
        raise
    finally:
        report['elapsedSeconds'] = round(time.monotonic() - started, 3)
        write(args.report, json.dumps(report, indent=4) + '\n')
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
