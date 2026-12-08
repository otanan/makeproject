import {expect, test, type APIRequestContext, type Page} from '@playwright/test';
import {settingsSection} from './settingsFixture';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import {join} from 'node:path';
import {resetLibrary} from './libraryFixture';

const projectKey = 'source/projects/Typst/Presentation.yaml';
const fileKey = 'source/files/typst/presentation.typ';

async function service(request: APIRequestContext, action: string, payload: Record<string, unknown> = {}) {
    const healthResponse = await request.get('/api/health');
    const health = await healthResponse.json();
    expect(health.isolated_tests).toBe(true);
    const response = await request.post('/api/library', {
        headers: {Origin: new URL(healthResponse.url()).origin},
        data: {version: 1, action, ...payload},
    });
    expect(response.ok()).toBe(true);
    const result = await response.json();
    expect(result.ok, result.error?.message).toBe(true);
    return result.data;
}

async function ready(page: Page) {
    await page.goto('/?diagnostics=1');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(key => !!(window as any).__makeprojectEditors?.has(key), projectKey)).toBe(true);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getPending())).toBe(false);
}

async function setEditor(page: Page, key: string, value: string) {
    await page.evaluate(({key, value}) => (window as any).__makeprojectEditors.get(key).setValue(value), {key, value});
}

async function previewText(page: Page) {
    return page.evaluate(() => {
        const collect = (nodes: any[]): string[] => nodes.flatMap(node => node.kind === 'file' ? [node.content || ''] : collect(node.children || []));
        return collect((window as any).__MAKEPROJECT_LAB__.getResult()?.tree || []).join('\n');
    });
}

test.beforeEach(async ({request}) => {await resetLibrary(request);});

test('Cmd+S persists actual templates, and reopening retains selection and Details', async ({page, request}) => {
    await ready(page);
    await setEditor(page, fileKey, 'Saved file: {mp:title}\nInline Python: {mp.py: 6 * 7}\n');
    await page.getByRole('textbox', {name: 'Project title', exact: true}).fill('Persistent project');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
    await page.keyboard.press('Meta+s');
    await expect(page.getByRole('button', {name: 'Save templates', exact: true})).toBeDisabled();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
    const saved = await service(request, 'load');
    expect(saved.workspace.files['typst/presentation.typ']).toContain('Saved file:');
    const disk = await readFile(join(saved.root, 'library/files/typst/presentation.typ'), 'utf8');
    expect(disk).toBe(saved.workspace.files['typst/presentation.typ']);
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).toHaveValue('Persistent project');
    await expect.poll(() => previewText(page)).toContain('Inline Python: 42');
});

test('unsaved drafts recover after reload without silently overwriting saved files', async ({page, request}) => {
    await ready(page);
    const saved = await service(request, 'load');
    await setEditor(page, fileKey, 'Recovered draft {mp.py: 2 + 3}');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    const untouched = await service(request, 'load');
    expect(untouched.workspace.files['typst/presentation.typ']).toBe(saved.workspace.files['typst/presentation.typ']);
    page.once('dialog', dialog => void dialog.accept());
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('Recovered draft {mp.py: 2 + 3}');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
});

test('Details are parsed from YAML and use engine defaults, with values retained per project', async ({page}) => {
    await ready(page);
    await setEditor(page, projectKey, '# ---\n# fields:\n#   - token: audience\n#     label: Audience\n#     placeholder: Who is this for?\n#     default: Readers\n# ---\n- file: details.txt\n  content: "Hello {mp:audience}"\n');
    const field = page.getByRole('textbox', {name: 'Audience', exact: true});
    await expect(field).toBeVisible();
    await expect(field).toHaveAttribute('placeholder', 'Who is this for?');
    await expect(page.getByRole('textbox', {name: 'Venue', exact: true})).toHaveCount(0);
    await expect.poll(() => previewText(page)).toBe('Hello Readers');
    await field.fill('Colleagues');
    await expect.poll(() => previewText(page)).toBe('Hello Colleagues');
    await page.getByRole('tree', {name: 'Project templates', exact: true}).getByRole('treeitem', {name: 'Notes', exact: true}).click();
    await page.getByRole('textbox', {name: 'Project title', exact: true}).fill('Separate title');
    await page.getByRole('tree', {name: 'Project templates', exact: true}).getByRole('treeitem', {name: 'Presentation', exact: true}).click();
    await expect(field).toHaveValue('Colleagues');
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).toHaveValue('Geometry & Topology');
});

test('custom Python tokens and the preamble run in both preview and generation', async ({page, request}) => {
    await ready(page);
    await setEditor(page, projectKey, '- file: answer.txt\n  template: typst/presentation.typ\n');
    await setEditor(page, fileKey, 'Token {mp:answer}; inline {mp.py: base + 3}\n');
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Python');
    await page.evaluate(value => (window as any).__makeprojectEditors.get('source/settings/preamble.py').setValue(value), 'base = 40');
    await page.getByRole('button', {name: 'Done', exact: true}).click();
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await page.locator('.token-sidebar').getByRole('button', {name: 'New token', exact: true}).click();
    await page.getByRole('textbox', {name: 'Token name', exact: true}).fill('answer');
    await page.getByRole('button', {name: 'Create token', exact: true}).click();
    await page.getByRole('combobox', {name: 'Type for token answer', exact: true}).selectOption('python');
    await page.evaluate(value => (window as any).__makeprojectEditors.get('source/tokens/answer.py').setValue(value), 'base + 2');
    await expect.poll(() => previewText(page)).toBe('Token 42; inline 43\n');
    const destination = await mkdtemp('/private/tmp/makeproject-migration-ui-');
    try {
        await page.getByRole('button', {name: 'Generate project…', exact: true}).click();
        await page.getByRole('textbox', {name: 'Destination folder', exact: true}).fill(destination);
        await page.getByRole('button', {name: 'Generate', exact: true}).click();
        await expect(page.getByRole('dialog')).toHaveCount(0);
        expect(await readFile(join(destination, 'answer.txt'), 'utf8')).toBe('Token 42; inline 43\n');
        const before = await service(request, 'load');
        expect(before.settings.python_preamble).toBe('');
        await page.getByRole('button', {name: 'Generate project…', exact: true}).click();
        await page.getByRole('button', {name: 'Generate', exact: true}).click();
        await expect(page.getByRole('region', {name: 'Existing files'})).toBeVisible();
        expect(await readFile(join(destination, 'answer.txt'), 'utf8')).toBe('Token 42; inline 43\n');
        await page.getByRole('button', {name: 'Cancel', exact: true}).click();
        await expect(page.getByRole('dialog')).toHaveCount(0);
    } finally {await rm(destination, {recursive: true, force: true});}
});

test('external file changes block a stale save while retaining the user draft', async ({page, request}) => {
    await ready(page);
    await setEditor(page, fileKey, 'My unsaved draft');
    const other = await service(request, 'load');
    other.workspace.files['typst/presentation.typ'] = 'Changed outside this editor';
    await service(request, 'save', {workspace: other.workspace, expectedRevision: other.revision, settings: other.settings});
    await page.getByRole('button', {name: 'Save templates', exact: true}).click();
    await expect(page.locator('.library-error')).toBeVisible();
    expect((await service(request, 'load')).workspace.files['typst/presentation.typ']).toBe('Changed outside this editor');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('My unsaved draft');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.requestClose());
    await expect(page.getByRole('dialog')).toContainText('Save changes before closing?');
    await page.getByRole('button', {name: 'Cancel', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('edits typed during a save remain dirty after the earlier save completes', async ({page, request}) => {
    await ready(page);
    let release!: () => void;
    const held = new Promise<void>(resolve => {release = resolve;});
    let saveReached!: () => void;
    const reached = new Promise<void>(resolve => {saveReached = resolve;});
    await page.route('**/api/library', async route => {
        if (route.request().postDataJSON().action !== 'save') {await route.continue(); return;}
        const response = await route.fetch();
        saveReached();
        await held;
        await route.fulfill({response});
    });
    await setEditor(page, fileKey, 'First saved text');
    await page.getByRole('button', {name: 'Save templates', exact: true}).click();
    await reached;
    await setEditor(page, fileKey, 'Newer unsaved text');
    release();
    await expect(page.locator('.save-status')).toContainText('Unsaved changes');
    const disk = await service(request, 'load');
    expect(disk.workspace.files['typst/presentation.typ']).toBe('First saved text');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('Newer unsaved text');
});

test('temporary performance demos never save sample additions into the real library', async ({page, request}) => {
    await ready(page);
    const before = await service(request, 'load');
    await page.getByRole('button', {name: 'Help', exact: true}).click();
    await page.getByRole('button', {name: '1,000-file library', exact: true}).click();
    await expect(page.locator('.demo-banner')).toBeVisible();
    await expect(page.getByRole('button', {name: 'Save templates', exact: true})).toBeDisabled();
    await page.waitForTimeout(500);
    const after = await service(request, 'load');
    expect(after.workspace).toEqual(before.workspace);
    await page.getByRole('button', {name: 'Return to library', exact: true}).click();
    await expect(page.locator('.demo-banner')).toHaveCount(0);
    expect(await page.evaluate(() => Object.keys((window as any).__MAKEPROJECT_LAB__.getState().workspace.files).filter(path => path.startsWith('_Benchmarks')))).toEqual([]);
});

test('a new template in a nested path saves cleanly and survives reopening', async ({page, request}) => {
    await ready(page);
    await page.getByRole('button', {name: 'New file template', exact: true}).click();
    const name = page.getByRole('textbox', {name: 'Name', exact: true});
    await expect(name).toBeFocused();
    await name.fill('New/Nested/example.typ');
    await page.getByRole('button', {name: 'Create', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    // Structural creation now commits immediately, as in the desktop library.
    await expect(page.getByRole('button', {name: 'Save templates', exact: true})).toBeDisabled();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
    const saved = await service(request, 'load');
    expect(saved.workspace.files['New/Nested/example.typ']).toContain('Inline Python: {mp.py: 2 + 3}');
    expect(saved.workspace.folders).toContain('New/Nested');
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().file)).toBe('New/Nested/example.typ');
});

const legacyWorkspace = {
    projects: {'Legacy.yaml': '- file: legacy.txt\n  template: legacy.txt\n'},
    files: {'legacy.txt': 'Earlier Lab edits: {mp:title} · {mp.py: 2 + 3}'},
    folders: [],
};
const legacyState = {
    workspace: legacyWorkspace, project: 'Legacy.yaml', file: 'legacy.txt',
    title: 'Preserved title', tokens: {}, appearance: 'dark', fontSize: 14,
    layout: {left: 230, right: 360, library: 215, main: 47, preview: 52},
};

test('first filesystem launch keeps obsolete browser drafts separate from the new library', async ({page, request}) => {
    const snapshot = await service(request, 'load');
    const health = await (await request.get('/api/health')).json();
    expect(health.isolated_tests).toBe(true);
    expect(snapshot.root).toBe(health.library_data_dir);
    expect(snapshot.root).toMatch(/^(\/private)?\/tmp\//);
    // This test alone recreates first launch, only inside the host's explicitly
    // disposable library. The original application and normal Lab are excluded.
    await rm(join(snapshot.root, 'library'), {recursive: true, force: true});
    await rm(join(snapshot.root, 'session.json'), {force: true});
    await page.addInitScript(state => localStorage.setItem('makeproject.tauri.prototype.v1', JSON.stringify(state)), legacyState);
    await page.goto('/?diagnostics=1');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).not.toHaveValue('Preserved title');
    const migrated = await service(request, 'load');
    expect(migrated.workspace.projects['Legacy.yaml']).toBeUndefined();
    expect(migrated.workspace.files['legacy.txt']).toBeUndefined();
    expect(await page.evaluate(() => JSON.parse(localStorage.getItem('makeproject.tauri.prototype.v1') || 'null'))).toEqual(legacyState);
});

test('an existing filesystem library takes precedence over stale legacy browser storage', async ({page, request}) => {
    await page.addInitScript(state => localStorage.setItem('makeproject.tauri.prototype.v1', JSON.stringify(state)), legacyState);
    await ready(page);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.projects['Legacy.yaml'])).toBeUndefined();
    const snapshot = await service(request, 'load');
    expect(snapshot.workspace.files['legacy.txt']).toBeUndefined();
    expect(snapshot.workspace.projects['Typst/Presentation.yaml']).toBeDefined();
});

test('edits made while a demo recovery write is pending survive returning to the library', async ({page, request}) => {
    await ready(page);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    let release!: () => void;
    const held = new Promise<void>(resolve => {release = resolve;});
    let reached!: () => void;
    const pending = new Promise<void>(resolve => {reached = resolve;});
    let intercepted = false;
    await page.route('**/api/library', async route => {
        if (route.request().postDataJSON().action !== 'session' || intercepted) {await route.continue(); return;}
        intercepted = true;
        const response = await route.fetch();
        reached();
        await held;
        await route.fulfill({response});
    });
    await page.getByRole('button', {name: 'Help', exact: true}).click();
    await page.getByRole('button', {name: '10,000-line editor', exact: true}).click();
    await pending;
    await page.getByRole('textbox', {name: 'Project title', exact: true}).fill('Edited during recovery');
    await setEditor(page, fileKey, 'Keep this draft too');
    release();
    await expect(page.locator('.demo-banner')).toBeVisible();
    const snapshot = await service(request, 'load');
    expect(snapshot.session.state.title).toBe('Edited during recovery');
    expect(snapshot.session.state.workspace.files['typst/presentation.typ']).toBe('Keep this draft too');
    await page.getByRole('button', {name: 'Return to library', exact: true}).click();
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).toHaveValue('Edited during recovery');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('Keep this draft too');
});

test('new-template validation keeps invalid and case-colliding names out of the workspace', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'New file template', exact: true}).click();
    const name = page.getByRole('textbox', {name: 'Name', exact: true});
    await name.fill('bad:name.txt');
    await page.getByRole('button', {name: 'Create', exact: true}).click();
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText('without colons');
    await name.fill('typst/Presentation.typ');
    await page.getByRole('button', {name: 'Create', exact: true}).click();
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText('case');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/Presentation.typ'])).toBeUndefined();
    await expect(name).toHaveValue('typst/Presentation.typ');
    await name.fill('typst/valid-new.typ');
    await page.getByRole('button', {name: 'Create', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/valid-new.typ'])).toContain('{mp.py: 2 + 3}');
});

test('reload prevents edits and modal switches while saved files are being loaded', async ({page, request}) => {
    await ready(page);
    await setEditor(page, fileKey, 'Unsaved draft to discard');
    const disk = await service(request, 'load');
    disk.workspace.files['typst/presentation.typ'] = 'External version';
    await service(request, 'save', {workspace: disk.workspace, expectedRevision: disk.revision, settings: disk.settings});
    await page.getByRole('button', {name: 'Save templates', exact: true}).click();
    await expect(page.locator('.library-error')).toBeVisible();
    await page.getByRole('button', {name: 'Reload saved library…', exact: true}).click();
    let release!: () => void;
    const held = new Promise<void>(resolve => {release = resolve;});
    let reached!: () => void;
    const pending = new Promise<void>(resolve => {reached = resolve;});
    await page.route('**/api/library', async route => {
        if (route.request().postDataJSON().action !== 'load') {await route.continue(); return;}
        const response = await route.fetch();
        reached(); await held; await route.fulfill({response});
    });
    await page.getByRole('button', {name: 'Discard drafts and reload', exact: true}).click();
    await pending;
    await expect(page.getByRole('button', {name: 'Cancel', exact: true})).toBeDisabled();
    await expect(page.locator('.workspace')).toHaveAttribute('inert', '');
    await page.keyboard.press('Meta+,');
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toContainText('Reload saved templates?');
    release();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('External version');
});

test('an obsolete invalid browser draft is retained without being used as a library seed', async ({page, request}) => {
    const snapshot = await service(request, 'load');
    const health = await (await request.get('/api/health')).json();
    expect(health.isolated_tests).toBe(true);
    expect(snapshot.root).toBe(health.library_data_dir);
    expect(snapshot.root).toMatch(/^(\/private)?\/tmp\//);
    await rm(join(snapshot.root, 'library'), {recursive: true, force: true});
    await rm(join(snapshot.root, 'session.json'), {force: true});
    const damaged = {...legacyState, workspace: {...legacyWorkspace, files: {'bad:name.txt': 'Keep this original text'}}};
    await page.addInitScript(state => localStorage.setItem('makeproject.tauri.prototype.v1', JSON.stringify(state)), damaged);
    await page.goto('/?diagnostics=1');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(page.locator('.library-error')).toHaveCount(0);
    expect(await page.evaluate(() => JSON.parse(localStorage.getItem('makeproject.tauri.prototype.v1') || 'null'))).toEqual(damaged);
    const clean = await service(request, 'load');
    expect(clean.workspace.projects['Typst/Presentation.yaml']).toBeDefined();
    expect(clean.workspace.files['bad:name.txt']).toBeUndefined();
});
