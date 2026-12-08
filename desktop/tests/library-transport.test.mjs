import assert from 'node:assert/strict';
import {mkdtempSync, readFileSync, writeFileSync, chmodSync, rmSync, existsSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import test from 'node:test';
import {stripTypeScriptTypes} from 'node:module';

const temporary = mkdtempSync(join(tmpdir(), 'makeproject-transport-test-'));
const transformed = stripTypeScriptTypes(readFileSync(new URL('../scripts/previewBridge.ts', import.meta.url), 'utf8'), {mode: 'transform'});
const modulePath = join(temporary, 'bridge.mjs');
writeFileSync(modulePath, transformed);
const {LibrarySupervisor, PreviewSupervisor, validateBrowserLibraryRequest} = await import(pathToFileURL(modulePath).href);
const workerPath = join(temporary, 'worker.py');
writeFileSync(workerPath, `#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
service = '--service' in sys.argv
for line in sys.stdin:
    request = json.loads(line)
    time.sleep(request.get('delay', 0))
    if service:
        root = Path(os.environ['MAKEPROJECT_LAB_DATA_DIR'])
        root.mkdir(parents=True, exist_ok=True)
        with (root / 'commits.log').open('a') as stream:
            stream.write(request['action'] + '\\n')
        response = {'ok': True, 'data': {'action': request['action'], 'pid': os.getpid()}}
    else:
        response = {'revision': request['revision'], 'tree': [], 'elapsed_ms': 0}
    try:
        print(json.dumps(response), flush=True)
    except BrokenPipeError:
        break
`);
chmodSync(workerPath, 0o755);
const savedWorker = process.env.MAKEPROJECT_PROTOTYPE_WORKER;
const savedData = process.env.MAKEPROJECT_LAB_DATA_DIR;
process.env.MAKEPROJECT_PROTOTYPE_WORKER = workerPath;
process.env.MAKEPROJECT_LAB_DATA_DIR = temporary;

const wait = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));

try {
    await test('browser permits uploaded bytes but cannot request reads of arbitrary local paths', () => {
        assert.throws(() => validateBrowserLibraryRequest({version: 1, action: 'manage', operation: {kind: 'import_paths', paths: ['/private/secret']}}), /only available in the desktop app/);
        assert.doesNotThrow(() => validateBrowserLibraryRequest({version: 1, action: 'manage', operation: {kind: 'import_entries', entries: [{path: 'image.svg', kind: 'file', data: 'PHN2Zy8+'}]}}));
        assert.throws(() => validateBrowserLibraryRequest({version: 2, action: 'manage'}), /Invalid library protocol/);
        assert.throws(() => validateBrowserLibraryRequest({version: 1}), /Invalid library protocol/);
        assert.equal(existsSync(join(temporary, 'commits.log')), false);
    });

    await test('library operations serialize on one stable process', async () => {
        const service = new LibrarySupervisor(temporary);
        try {
            const first = service.request({version: 1, action: 'save-first', delay: 0.1});
            const second = service.request({version: 1, action: 'save-second'});
            const [one, two] = await Promise.all([first, second]);
            assert.equal(one.ok, true);
            assert.equal(two.ok, true);
            assert.equal(one.data.pid, two.data.pid);
            assert.deepEqual(readFileSync(join(temporary, 'commits.log'), 'utf8').trim().split('\n'), ['save-first', 'save-second']);
        } finally { service.stop(); }
    });

    await test('cancelling a preview does not interrupt a library commit', async () => {
        const service = new LibrarySupervisor(temporary);
        const preview = new PreviewSupervisor(temporary);
        try {
            const save = service.request({version: 1, action: 'save-during-preview', delay: 0.2});
            const render = preview.preview({revision: 1, yaml: '[]', title: '', tokens: {}, files: {}, delay: 2});
            await wait(40);
            preview.cancel();
            assert.match((await render).error.message, /superseded/);
            assert.equal((await save).ok, true);
            assert.match(readFileSync(join(temporary, 'commits.log'), 'utf8'), /save-during-preview/);
        } finally { service.stop(); preview.stop(); }
    });

    await test('service shutdown waits for the active write and rejects new work', async () => {
        const service = new LibrarySupervisor(temporary);
        const save = service.request({version: 1, action: 'save-before-close', delay: 0.2});
        await wait(30);
        service.stop();
        assert.equal((await save).ok, true);
        assert.match(readFileSync(join(temporary, 'commits.log'), 'utf8'), /save-before-close/);
        await assert.rejects(service.request({version: 1, action: 'too-late'}), /closing/);
    });

    await test('oversized service requests are rejected before starting work', async () => {
        const service = new LibrarySupervisor(temporary);
        await assert.rejects(service.request({version: 1, action: 'oversized', content: 'x'.repeat(17 * 1024 * 1024)}), /16 MB/);
        service.stop();
        assert.doesNotMatch(readFileSync(join(temporary, 'commits.log'), 'utf8'), /oversized/);
    });
} finally {
    if (savedWorker === undefined) delete process.env.MAKEPROJECT_PROTOTYPE_WORKER;
    else process.env.MAKEPROJECT_PROTOTYPE_WORKER = savedWorker;
    if (savedData === undefined) delete process.env.MAKEPROJECT_LAB_DATA_DIR;
    else process.env.MAKEPROJECT_LAB_DATA_DIR = savedData;
    await wait(80);
    if (existsSync(temporary)) rmSync(temporary, {recursive: true, force: true});
}
