"""Verify packaged window restoration using only explicit temporary app state.

No Accessibility or screen capture permissions are needed. The app's opt-in
window fixture reports actual native geometry; normal app launches cannot write
this report. Each fixture launches its own incognito webview and temporary
library, and terminates only that test process through AppKit.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--app', type=Path, default=root / '_AI/build/MakeProject.app')
parser.add_argument('--output', type=Path, default=root / '_AI/migration-04/native-window-state.json')
args = parser.parse_args()


def close_test(app):
    if app.poll() is not None:
        return
    subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e',
        f'ObjC.import("AppKit"); $.NSRunningApplication.runningApplicationWithProcessIdentifier({app.pid}).terminate()'],
        capture_output=True, text=True, timeout=5)
    try:
        app.wait(timeout=10)
    except subprocess.TimeoutExpired:
        app.terminate()
        app.wait(timeout=5)
        raise RuntimeError('The isolated test app did not quit through its normal close guard.')


def run_fixture(directory, state, exercise=False):
    state_path = directory / 'window-state.json'
    report_path = directory / 'window-state.report.json'
    state_path.write_text(json.dumps(state))
    environment = {key: value for key, value in os.environ.items() if key not in {
        'MAKEPROJECT_LAB_TEST_REPORT', 'MAKEPROJECT_LAB_BENCH_REPORT',
        'MAKEPROJECT_LAB_BENCH_FIXTURE', 'MAKEPROJECT_LAB_TEST_OUTPUT_DIR',
        'MAKEPROJECT_LAB_WINDOW_TEST_EXERCISE',
    }}
    if exercise:
        environment['MAKEPROJECT_LAB_WINDOW_TEST_EXERCISE'] = '1'
        report_path = state_path.with_suffix('.sequence.json')
    with (directory / 'launch.log').open('w') as log:
        app = subprocess.Popen([str(args.app / 'Contents/MacOS/makeproject')], env={
            **environment,
            'MAKEPROJECT_LAB_DATA_DIR': str(directory / 'library-data'),
            'MAKEPROJECT_LAB_WINDOW_TEST_STATE': str(state_path),
        }, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 15
            report = None
            while time.monotonic() < deadline:
                if app.poll() is not None:
                    raise RuntimeError(f'Fixture exited early: {(directory / "launch.log").read_text()}')
                if report_path.exists():
                    try:
                        report = json.loads(report_path.read_text())
                        if (exercise and isinstance(report, list) and len(report) == 5) or (not exercise and report.get('actual')):
                            break
                    except json.JSONDecodeError:
                        pass
                time.sleep(0.05)
            if not report or (not exercise and not report.get('actual')):
                raise RuntimeError('The isolated native geometry report was not produced.')
            # Allow the debounced preference write before the normal Quit path.
            time.sleep(0.6)
        finally:
            close_test(app)
    return report, json.loads(state_path.read_text())


def contained(actual, screens):
    for screen in screens:
        work = screen['work']
        if actual['x'] >= work['x'] - 2 and actual['y'] >= work['y'] - 2 \
            and actual['x'] + actual['width'] <= work['x'] + work['width'] + 2 \
            and actual['y'] + actual['height'] <= work['y'] + work['height'] + 2:
            return True
    return False


checks = []
with tempfile.TemporaryDirectory(prefix='makeproject-window-check-') as temporary:
    base = Path(temporary)
    initial = {
        'version': 1,
        'normal': {'x': 70, 'y': 85, 'width': 1120, 'height': 710},
        'maximized': False,
        'monitor_name': None,
        'monitor_work_area': None,
    }
    first = base / 'normal'
    first.mkdir()
    report, saved = run_fixture(first, initial)
    actual = report['actual']['normal']
    assert contained(actual, report['monitors']), report
    assert abs(actual['width'] - saved['normal']['width']) <= 2, report
    assert abs(actual['height'] - saved['normal']['height']) <= 2, report
    assert saved['maximized'] is False, saved
    checks.append({'name': 'Native normal window geometry restores and persists', 'passed': True, 'report': report})

    second = base / 'offscreen'
    second.mkdir()
    offscreen = {**initial, 'normal': {'x': 80000, 'y': -80000, 'width': 8000, 'height': 6000},
                 'monitor_name': 'Disconnected display',
                 'monitor_work_area': {'x': 80000, 'y': -80000, 'width': 9000, 'height': 7000}}
    report, saved = run_fixture(second, offscreen)
    assert contained(report['actual']['normal'], report['monitors']), report
    assert saved['normal']['x'] != offscreen['normal']['x'], saved
    checks.append({'name': 'Disconnected display and oversized window recover onto a visible work area', 'passed': True, 'report': report})

    third = base / 'maximized'
    third.mkdir()
    maximized = {**initial, 'maximized': True}
    report, saved = run_fixture(third, maximized)
    assert report['actual']['maximized'] is True, report
    assert saved['maximized'] is True, saved
    assert saved['normal']['width'] <= 1120 and saved['normal']['height'] <= 710, saved
    if report['actual']['normal']['width'] > 1122 or report['actual']['normal']['height'] > 712:
        assert saved['normal'] != report['actual']['normal'], report
    checks.append({'name': 'Maximized window restores without replacing its normal-size preferences', 'passed': True, 'report': report})

    fourth = base / 'state-transitions'
    fourth.mkdir()
    sequence, saved = run_fixture(fourth, initial, exercise=True)
    steps = {item['step']: item['report'] for item in sequence}
    normal = steps['normal']['actual']['normal']
    assert steps['maximized']['actual']['maximized'] is True, sequence
    assert steps['maximized']['saved']['normal'] == normal, sequence
    assert steps['restored']['actual']['maximized'] is False, sequence
    for dimension in ('x', 'y', 'width', 'height'):
        assert abs(steps['restored']['actual']['normal'][dimension] - normal[dimension]) <= 2, sequence
    assert steps['minimized']['minimized'] is True, sequence
    assert steps['minimized']['saved']['normal'] == normal, sequence
    assert steps['shown']['actual']['normal'] == normal, sequence
    assert saved['normal'] == normal and saved['maximized'] is False, saved
    checks.append({'name': 'Native maximize, restore and minimize events retain the latest normal frame', 'passed': True, 'sequence': sequence})


args.output.parent.mkdir(parents=True, exist_ok=True)
result = {'passed': True, 'checks': checks, 'method': 'Packaged native geometry getters, isolated incognito webviews and temporary libraries; normal AppKit Quit for each test PID.'}
args.output.write_text(json.dumps(result, indent=4) + '\n')
print(json.dumps({'passed': True, 'checks': len(checks), 'report': str(args.output)}, indent=4))
