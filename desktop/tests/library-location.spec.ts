import {expect, test, type APIRequestContext, type Page} from '@playwright/test';
import {settingsSection} from './settingsFixture';
import {mkdtemp, mkdir, readFile, realpath, rename, rm, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {randomUUID} from 'node:crypto';
import {INITIAL_WORKSPACE} from '../src/fixtures';
import {DEFAULT_SETTINGS, DEFAULT_STATE} from '../src/workspaceState';
import type {LibraryLocationInfo, LibrarySnapshot} from '../src/serviceTypes';

const filePath = 'typst/presentation.typ';
const fileKey = `source/files/${filePath}`;
test.setTimeout(60000);
let bootstrap = '';
let fixtures = '';
let originalRoute: Buffer | null = null;
let originalLocation: LibraryLocationInfo | null = null;

async function call<T = LibrarySnapshot>(request: APIRequestContext, action: string, payload: Record<string, unknown> = {}): Promise<T> {
    const health = await request.get('/api/health');
    expect((await health.json()).isolated_tests, 'Location tests require an explicitly isolated host').toBe(true);
    const response = await request.post('/api/library', {
        headers: {Origin: new URL(health.url()).origin}, data: {version: 1, action, ...payload},
    });
    expect(response.ok()).toBe(true);
    const result = await response.json();
    expect(result.ok, result.error?.message).toBe(true);
    return result.data;
}

async function location(request: APIRequestContext) {
    return call<LibraryLocationInfo>(request, 'get_location');
}

function cleanSession(snapshot: LibrarySnapshot) {
    return {
        version: 1, baseRevision: snapshot.revision, dirty: false,
        state: {...structuredClone(DEFAULT_STATE), workspace: snapshot.workspace, settings: snapshot.settings},
    };
}

async function ready(page: Page) {
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors?.has(key), fileKey)).toBe(true);
}

async function reviewLocation(page: Page, destination: string, mode: 'copy' | 'existing') {
    if (!await page.getByRole('dialog', {name: 'Settings', exact: true}).isVisible()) {
        await page.getByRole('button', {name: 'Settings', exact: true}).click();
    }
    await settingsSection(page, 'Library');
    await page.getByRole('textbox', {name: 'Library folder', exact: true}).fill(destination);
    await page.getByRole('radio', {name: mode === 'copy' ? /^Copy current library/ : /^Open existing library/}).check();
    await page.getByRole('button', {name: 'Review folder change…', exact: true}).click();
    await expect(page.getByRole('dialog', {name: mode === 'copy' ? 'Copy your library to this folder?' : 'Open this library?', exact: true})).toBeVisible();
}

async function switchLocation(page: Page, destination: string, mode: 'copy' | 'existing', dirty = false) {
    await reviewLocation(page, destination, mode);
    await page.getByRole('dialog').getByRole('button', {
        name: mode === 'copy' ? 'Copy and use folder' : dirty ? 'Save and switch' : 'Open library', exact: true,
    }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getLibrarySnapshot()?.root)).toBe(destination);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getLibraryReady())).toBe(true);
}

async function setFile(page: Page, text: string, key = fileKey) {
    await page.evaluate(({key, text}) => (window as any).__makeprojectEditors.get(key).setValue(text), {key, text});
}

async function appendWithUndo(page: Page, text: string, key = fileKey) {
    await page.evaluate(({key, text}) => {
        const editor = (window as any).__makeprojectEditors.get(key);
        const model = editor.getModel();
        const line = model.getLineCount();
        const column = model.getLineMaxColumn(line);
        editor.pushUndoStop();
        editor.executeEdits('location-test', [{range: {startLineNumber: line, startColumn: column, endLineNumber: line, endColumn: column}, text}]);
        editor.pushUndoStop();
    }, {key, text});
}

test.beforeEach(async ({request}) => {
    bootstrap = ''; fixtures = ''; originalRoute = null; originalLocation = null;
    const health = await (await request.get('/api/health')).json();
    expect(health.isolated_tests, 'Refusing to alter a normal browser library').toBe(true);
    bootstrap = await realpath(health.library_data_dir);
    expect(bootstrap).toMatch(/^\/private\/tmp\/[^/]+/);
    const currentLocation = await location(request);
    // A previous test must leave its routing intact. Never adopt a real library
    // into this suite merely because the browser server itself is isolated.
    expect(currentLocation.root).toBe(bootstrap);
    expect(currentLocation.defaultRoot).toBe(bootstrap);
    originalLocation = currentLocation;
    try {originalRoute = await readFile(join(bootstrap, 'library-location.json'));}
    catch (error) {if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;}
    fixtures = await mkdtemp('/private/tmp/makeproject-location-test-');
    const snapshot = await call(request, 'load', {seed: INITIAL_WORKSPACE});
    const saved = await call(request, 'save', {
        workspace: INITIAL_WORKSPACE, settings: DEFAULT_SETTINGS, expectedRevision: snapshot.revision,
        expectedLocation: originalLocation.token,
    });
    await call(request, 'session', {state: cleanSession(saved), expectedLocation: originalLocation.token});
});

test.afterEach(async ({context, request}) => {
    // Disposing pages first prevents a trailing recovery-draft debounce from
    // writing after restoration. These are only this test's browser pages.
    await Promise.all(context.pages().map(page => page.close({runBeforeUnload: false})));
    if (!bootstrap || !originalLocation) return;
    const active = await location(request);
    expect(active.root === bootstrap || !!fixtures && active.root.startsWith(`${fixtures}/`),
        'Cleanup must never write outside this test’s bootstrap and fixtures').toBe(true);
    let current: LibrarySnapshot | undefined;
    if (active.available !== false) {
        const snapshot = await call(request, 'load');
        current = await call<LibrarySnapshot>(request, 'save', {
            workspace: snapshot.workspace, settings: snapshot.settings,
            expectedRevision: snapshot.revision, expectedLocation: active.token,
        });
        await call(request, 'session', {state: cleanSession(current), expectedLocation: active.token});
    }
    if (active.root !== bootstrap) {
        await call(request, 'configure_location', {
            mode: 'existing', destination: bootstrap, operationId: randomUUID(), expectedLocation: active.token,
            ...(current ? {expectedRevision: current.revision, session: cleanSession(current)} : {}),
        });
    }
    // This sole direct routing-file change belongs to the disposable harness:
    // restore the original config (normally absent), including its old token.
    const route = join(bootstrap, 'library-location.json');
    if (originalRoute) await writeFile(route, originalRoute);
    else await rm(route, {force: true});
    const restored = await location(request);
    expect(restored.root).toBe(bootstrap);
    expect(restored.token).toBe(originalLocation.token);
    if (fixtures) await rm(fixtures, {recursive: true});
});

test('copying includes dirty drafts and Python settings, preserves the source, and recovers after reload', async ({page, request}) => {
    await ready(page);
    const before = await call(request, 'load');
    await setFile(page, 'Unsaved source for the copied library\n');
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Python');
    await page.evaluate(value => (window as any).__makeprojectEditors.get('source/settings/preamble.py').setValue(value), 'copied_library_value = 42');
    await settingsSection(page, 'Generation');
    await page.getByRole('textbox', {name: 'Default destination folder', exact: true}).fill(fixtures);
    const destination = join(fixtures, 'copied-library');
    await switchLocation(page, destination, 'copy');
    const copied = await call(request, 'load');
    expect(copied.workspace).toEqual(before.workspace);
    expect(copied.settings).toEqual(before.settings);
    expect((copied.session as any).state.workspace.files[filePath]).toBe('Unsaved source for the copied library\n');
    expect((copied.session as any).state.settings.python_preamble).toBe('copied_library_value = 42');
    expect((copied.session as any).dirty).toBe(true);
    expect(await readFile(join(bootstrap, 'library/files', filePath), 'utf8')).toBe(before.workspace.files[filePath]);
    expect(JSON.parse(await readFile(join(bootstrap, 'library/settings.json'), 'utf8'))).toEqual(before.settings);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('Unsaved source for the copied library\n');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.python_preamble)).toBe('copied_library_value = 42');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().defaultDestination)).toBe(fixtures);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
});

test('opening another library saves current edits and cannot undo into active or cached models from identical paths', async ({page}) => {
    await ready(page);
    const destination = join(fixtures, 'second-library');
    await switchLocation(page, destination, 'copy');
    await setFile(page, 'The second library owns this text\n');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.save());
    await switchLocation(page, bootstrap, 'existing');
    await appendWithUndo(page, '\nOnly the first library has this edit');
    const sourceModel = await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getModel().uri.toString(), fileKey);
    const tree = page.getByRole('tree', {name: 'File templates', exact: true});
    await tree.locator('[data-path="python-demo.txt"]').click();
    const demoKey = 'source/files/python-demo.txt';
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.has(key), demoKey)).toBe(true);
    await appendWithUndo(page, '\nAn idle cached model from the first library', demoKey);
    await tree.locator('[data-path="typst/presentation.typ"]').click();
    await switchLocation(page, destination, 'existing', true);
    const active = await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        const value = editor.getValue();
        const uri = editor.getModel().uri.toString();
        editor.trigger('location-test', 'undo', null);
        return {value, uri};
    }, fileKey);
    expect(active.value).toBe('The second library owns this text\n');
    expect(active.uri).not.toBe(sourceModel);
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), fileKey)).toBe(active.value);
    expect(await readFile(join(bootstrap, 'library/files', filePath), 'utf8')).toContain('Only the first library has this edit');
    await tree.locator('[data-path="python-demo.txt"]').click();
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.has(key), demoKey)).toBe(true);
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).trigger('location-test', 'undo', null), demoKey);
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), demoKey)).toBe(INITIAL_WORKSPACE.files['python-demo.txt']);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
});

test('a nonempty copy destination leaves its contents, active library and current edits intact', async ({page, request}) => {
    await ready(page);
    await setFile(page, 'Keep my current draft');
    const before = await location(request);
    const occupied = join(fixtures, 'occupied');
    await mkdir(occupied);
    await writeFile(join(occupied, 'keep.txt'), 'Existing unrelated file');
    await reviewLocation(page, occupied, 'copy');
    await page.getByRole('button', {name: 'Copy and use folder', exact: true}).click();
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText(/empty folder/i);
    expect(await location(request)).toEqual(before);
    expect(await readFile(join(occupied, 'keep.txt'), 'utf8')).toBe('Existing unrelated file');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('Keep my current draft');
});

test('a lost configure reply reconciles only its committed operation before recovery autosave resumes', async ({page, request}) => {
    await ready(page);
    await setFile(page, 'The last keystroke before the location change');
    let operationId = '';
    await page.route('**/api/library', async route => {
        const body = route.request().postDataJSON();
        if (body.action !== 'configure_location' || operationId) {await route.continue(); return;}
        operationId = body.operationId;
        const response = await route.fetch();
        expect((await response.json()).ok).toBe(true);
        await route.fulfill({status: 503, contentType: 'text/plain', body: 'Simulated reply lost after activation'});
    });
    const destination = join(fixtures, 'reply-recovered');
    await switchLocation(page, destination, 'copy');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getLibrarySnapshot().session.completedLocationId)).toBe(operationId);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    const durable = await call(request, 'load');
    expect(operationId).not.toBe('');
    expect(durable.root).toBe(destination);
    expect((durable.session as any).state.workspace.files[filePath]).toBe('The last keystroke before the location change');
    expect((durable.session as any).baseRevision).toBe(durable.revision);
    await expect(page.locator('.library-error')).toHaveCount(0);
});

test('a stale tab cannot flush its recovery draft into the newly activated library', async ({page, context, request}) => {
    await ready(page);
    const other = await context.newPage();
    await ready(other);
    await other.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    const destination = join(fixtures, 'active-in-another-tab');
    await switchLocation(page, destination, 'copy');
    await setFile(other, 'Stale tab must not replace the active library');
    const failure = await other.evaluate(async () => {
        try {await (window as any).__MAKEPROJECT_LAB__.flushDraft(); return '';}
        catch (error) {return String(error);}
    });
    expect(failure).toMatch(/location|another window|changed/i);
    const current = await call(request, 'load');
    expect(current.root).toBe(destination);
    expect((current.session as any).state.workspace.files[filePath]).not.toContain('Stale tab');
    expect(await other.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('Stale tab must not replace the active library');
});

test('a missing active folder is not recreated and can be located through recovery Settings', async ({page, request}) => {
    await ready(page);
    const destination = join(fixtures, 'before-external-move');
    const relocated = join(fixtures, 'after-external-move');
    await switchLocation(page, destination, 'copy');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    await rename(destination, relocated);
    await page.reload();
    const locate = page.getByRole('button', {name: 'Locate library…', exact: true});
    await expect(locate).toBeVisible();
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getLibraryReady())).toBe(false);
    expect((await location(request)).available).toBe(false);
    await expect(realpath(destination)).rejects.toMatchObject({code: 'ENOENT'});
    await locate.click();
    await settingsSection(page, 'Library');
    await expect(page.getByRole('radio', {name: /^Copy current library/})).toBeDisabled();
    await switchLocation(page, relocated, 'existing');
    expect((await location(request)).root).toBe(relocated);
    await expect(page.locator('.library-error')).toHaveCount(0);
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.has(key), fileKey)).toBe(true);
});
