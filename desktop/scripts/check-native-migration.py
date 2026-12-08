"""Check real native first-run chooser/reveal/import using background fixtures.

No installed app or live library is opened. The exact supplied bundle is launched
nonfocusable below other windows, with temporary source and destination folders.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time


helper_spec = importlib.util.spec_from_file_location('packaged_migration_checks', Path(__file__).with_name('check-packaged-migration.py'))
helper = importlib.util.module_from_spec(helper_spec)
helper_spec.loader.exec_module(helper)


def frontmost_pid():
    command = 'ObjC.import("AppKit"); $.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier'
    result = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', command], capture_output=True, text=True, timeout=10)
    return result.stdout.strip() if result.returncode == 0 else None


def fixture(root, kind, worker):
    original, lab, destination = (root / name for name in ('pyqt', 'lab', 'new'))
    for path in (original, lab, destination):
        path.mkdir()
    yaml = '# Native upgrade fixture\n- file: upgraded.txt\n  content: |\n    Imported content\n'
    workspace = {'projects': {'First.yaml': yaml, 'Second.yaml': yaml.replace('Imported content', 'Second content')},
                 'files': {'source.typ': '// Native import fixture\n#set page(paper: "a4")\n= A heading\n'},
                 'binaryFiles': {}, 'folders': [], 'projectFolders': []}
    if kind == 'missing':
        helper.write(original / 'preferences.yaml', {'file_templates_dir': str(root / 'offline-volume')})
    else:
        for name, text in workspace['projects'].items():
            helper.write(original / 'project_templates' / name, text)
        for name, text in workspace['files'].items():
            helper.write(original / 'file_templates' / name, text)
        helper.write(original / 'preferences.yaml', {'appearance_mode': 'dark', 'editor_font_size': 17,
                     'ui_font_size': 13, 'last_template': 'First', 'python_preamble': 'import math'})
        helper.write(original / 'custom_tokens.yaml', {'author': 'Fixture author'})
    if kind == 'lab':
        with helper.Worker(worker, lab, original, root / 'unused-protected-lab', enabled=False) as process:
            snapshot = process.call('load', seed=workspace)
            state = {'workspace': snapshot['workspace'], 'settings': snapshot['settings'],
                     'project': 'First.yaml', 'file': 'source.typ', 'title': 'Latest Lab title', 'tokens': {},
                     'appearance': 'light', 'fontSize': 18, 'uiFontSize': 14, 'resourcesCollapsed': True}
            state['workspace']['files']['source.typ'] += '// Latest unsaved edit\n'
            process.call('session', state={'version': 1, 'dirty': True, 'baseRevision': snapshot['revision'], 'state': state})
    return original, lab, destination


def check_case(app, kind, output):
    worker = app / 'Contents/Resources/worker/makeproject-prototype-worker'
    executable = app / 'Contents/MacOS/makeproject'
    with tempfile.TemporaryDirectory(prefix=f'makeproject-native-first-run-{kind}-', dir='/private/tmp') as temporary:
        root = Path(temporary).resolve()
        original, lab, destination = fixture(root, kind, worker)
        before = {str(path): helper.digest(path) for path in (original, lab)}
        report = root / 'native-report.json'
        log = output / f'native-first-run-{kind}.log'
        env = dict(os.environ)
        for key in ('MAKEPROJECT_LAB_STARTUP_REPORT', 'MAKEPROJECT_LAB_BENCH_REPORT', 'MAKEPROJECT_LAB_WINDOW_TEST_STATE', 'MAKEPROJECT_LAB_DATA_DIR'):
            env.pop(key, None)
        env.update(MAKEPROJECT_LIBRARY_DIR=str(destination), MAKEPROJECT_PYQT_SOURCE_DIR=str(original),
                   MAKEPROJECT_LAB_SOURCE_DIR=str(lab), MAKEPROJECT_MIGRATION_ENABLED='1',
                   MAKEPROJECT_LAB_TEST_REPORT=str(report), MAKEPROJECT_LAB_TEST_BACKGROUND='1')
        front_before = frontmost_pid()
        started = time.monotonic()
        with log.open('w') as stream:
            process = subprocess.Popen([str(executable)], env=env, stdout=stream, stderr=stream)
            try:
                deadline = time.monotonic() + 45
                while not report.exists() and time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise AssertionError(f'Native {kind} fixture exited: {process.returncode}; see {log}')
                    time.sleep(0.05)
                assert report.exists(), f'Native {kind} report timed out; see {log}'
                result = json.loads(report.read_text())
                result.update(case=kind, elapsedSeconds=round(time.monotonic() - started, 3), app=str(app))
                result['sourcesUnchanged'] = {str(path): helper.digest(path) for path in (original, lab)} == before
                result['foregroundBefore'] = front_before
                result['foregroundAfter'] = frontmost_pid()
                result['testTookForeground'] = result['foregroundAfter'] == str(process.pid)
                if result['passed']:
                    expected = 'fresh' if kind == 'missing' else kind
                    assert result['measurements']['selectedSource'] == expected
                    provenance = json.loads((destination / 'migration.json').read_text())
                    assert provenance['source'] == expected
                    if kind in ('pyqt', 'lab'):
                        expected_font = 17 if kind == 'pyqt' else 18
                        assert result['measurements']['snapshot']['fontSize'] == expected_font
                    if kind == 'lab':
                        assert result['measurements']['snapshot']['resourcesCollapsed']
                        session = json.loads((destination / 'session.json').read_text())
                        assert session['state']['workspace']['files']['source.typ'].endswith('// Latest unsaved edit\n')
                helper.write(output / f'native-first-run-{kind}.json', json.dumps(result, indent=4) + '\n')
                assert result['sourcesUnchanged'], 'Native check changed a source library'
                assert not result['testTookForeground'], 'Native fixture took foreground focus'
                assert result['passed'], result['checks']
                return {'case': kind, 'passed': True, 'checks': len(result['checks']), 'elapsedSeconds': result['elapsedSeconds'], 'sourcesUnchanged': True}
            finally:
                # Terminate only our diagnostic process after its durable work
                # and explicit draft flush have completed; no installed app PID.
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[2] / '_AI/prod')
    args = parser.parse_args()
    app = args.app.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=True)
    results = [check_case(app, kind, args.output) for kind in ('pyqt', 'lab', 'missing')]
    helper.write(args.output / 'native-first-run-summary.json', json.dumps(results, indent=4) + '\n')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
