import {expect, test, type APIRequestContext, type Page} from '@playwright/test';
import {readFile, readdir} from 'node:fs/promises';
import {join} from 'node:path';
import {resetLibrary} from './libraryFixture';

async function service(request: APIRequestContext, action: string, payload: Record<string, unknown> = {}) {
    const healthResponse = await request.get('/api/health');
    expect((await healthResponse.json()).isolated_tests).toBe(true);
    const response = await request.post('/api/library', {headers: {Origin: new URL(healthResponse.url()).origin}, data: {version: 1, action, ...payload}});
    expect(response.ok()).toBe(true);
    const result = await response.json();
    expect(result.ok, result.error?.message).toBe(true);
    return result.data;
}

async function ready(page: Page) {
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getPending())).toBe(false);
    await expect(page.locator('[data-testid="yaml-editor"] .monaco-editor')).toBeVisible();
}

const fileTree = (page: Page) => page.getByRole('tree', {name: 'File templates', exact: true});
const projectTree = (page: Page) => page.getByRole('tree', {name: 'Project templates', exact: true});

async function menu(page: Page, collection: 'files' | 'projects', path: string, action: string) {
    const tree = collection === 'files' ? fileTree(page) : projectTree(page);
    await tree.locator(`[data-path="${path}"]`).click({button: 'right'});
    await page.getByRole('menuitem', {name: action, exact: true}).click();
}

async function submitName(page: Page, name: string, button: string) {
    const input = page.getByRole('textbox', {name: 'Name', exact: true});
    await expect(input).toBeFocused();
    await input.fill(name);
    await page.getByRole('dialog').getByRole('button', {name: button, exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.locator('.save-status')).not.toContainText('Updating library');
}

async function editorValue(page: Page, key: string, text: string) {
    await page.evaluate(({key, text}) => (window as any).__makeprojectEditors.get(key).setValue(text), {key, text});
}

test.beforeEach(async ({request}) => {await resetLibrary(request);});

test('context New folder creates nested folders and an explicit empty row; project folders also work', async ({page, request}) => {
    await ready(page);
    await menu(page, 'files', 'typst', 'New folder…');
    await submitName(page, 'nested/empty', 'Create');
    await expect(fileTree(page).locator('[data-path="typst/nested/empty"]')).toBeVisible();
    await expect(fileTree(page).locator('[data-path="typst/nested/empty/:empty"]')).toContainText('Empty folder');
    await menu(page, 'projects', 'Typst', 'New folder…');
    await submitName(page, 'Teaching', 'Create');
    await menu(page, 'projects', 'Typst/Teaching', 'New project template…');
    await submitName(page, 'Lecture', 'Create');
    const saved = await service(request, 'load');
    expect(saved.workspace.folders).toContain('typst/nested/empty');
    expect(saved.workspace.projects['Typst/Teaching/Lecture.yaml']).toContain('{mp.py: 2 + 3}');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().project)).toBe('Typst/Teaching/Lecture.yaml');
});

test('duplicating asks for a selected name and copies current edits without saving the original', async ({page, request}) => {
    await ready(page);
    const before = await service(request, 'load');
    await editorValue(page, 'source/files/typst/presentation.typ', 'My unsaved source');
    await menu(page, 'files', 'typst/presentation.typ', 'Duplicate…');
    const input = page.getByRole('textbox', {name: 'Name', exact: true});
    await expect(input).toBeFocused();
    expect(await input.evaluate((element: HTMLInputElement) => element.value.slice(element.selectionStart!, element.selectionEnd!))).toBe('presentation copy');
    await submitName(page, 'Second.typ', 'Duplicate');
    const saved = await service(request, 'load');
    expect(saved.workspace.files['typst/Second.typ']).toBe('My unsaved source');
    expect(saved.workspace.files['typst/presentation.typ']).toBe(before.workspace.files['typst/presentation.typ']);
    expect(saved.session.state.workspace.files['typst/presentation.typ']).toBe('My unsaved source');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
});

test('rename refactors saved and draft projects separately and keeps the active model and undo history', async ({page, request}) => {
    await ready(page);
    const initial = await service(request, 'load');
    const sourceKey = 'source/files/typst/presentation.typ';
    await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        const model = editor.getModel();
        (window as any).__renameModel = model;
        editor.setPosition({lineNumber: 2, column: 4});
        editor.executeEdits('test', [{range: {startLineNumber: 2, startColumn: 4, endLineNumber: 2, endColumn: 4}, text: 'DRAFT'}]);
        editor.pushUndoStop();
        editor.setPosition({lineNumber: 2, column: 9});
    }, sourceKey);
    const draftYaml = initial.workspace.projects['Typst/Presentation.yaml'] + '\n# keep this draft only\n';
    await editorValue(page, 'source/projects/Typst/Presentation.yaml', draftYaml);
    await menu(page, 'files', 'typst/presentation.typ', 'Rename…');
    await submitName(page, 'Talk.typ', 'Rename');
    const saved = await service(request, 'load');
    expect(saved.workspace.files['typst/presentation.typ']).toBeUndefined();
    expect(saved.workspace.files['typst/Talk.typ']).toBe(initial.workspace.files['typst/presentation.typ']);
    expect(saved.workspace.projects['Typst/Presentation.yaml']).toContain('typst/Talk.typ');
    expect(saved.workspace.projects['Typst/Presentation.yaml']).not.toContain('draft only');
    expect(saved.session.state.workspace.projects['Typst/Presentation.yaml']).toContain('# keep this draft only');
    expect(saved.session.state.workspace.projects['Typst/Presentation.yaml']).toContain('typst/Talk.typ');
    await expect.poll(() => page.evaluate(() => !!(window as any).__makeprojectEditors.get('source/files/typst/Talk.typ'))).toBe(true);
    expect(await page.evaluate(() => {
        const editor = (window as any).__makeprojectEditors.get('source/files/typst/Talk.typ');
        return {same: editor.getModel() === (window as any).__renameModel, position: editor.getPosition(), text: editor.getValue()};
    })).toMatchObject({same: true, position: {lineNumber: 2, column: 9}});
    await page.evaluate(() => (window as any).__makeprojectEditors.get('source/files/typst/Talk.typ').trigger('test', 'undo', null));
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/Talk.typ'])).toBe(initial.workspace.files['typst/presentation.typ']);
});

test('dragging a folder to the root moves descendants and propagates references', async ({page, request}) => {
    await ready(page);
    const initial = await service(request, 'load');
    await page.evaluate(() => {
        const tree = document.querySelector('[data-library-root="files"]')!;
        const source = tree.querySelector('[data-path="typst/preamble"]')!;
        const transfer = new DataTransfer();
        source.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: transfer}));
        tree.dispatchEvent(new DragEvent('dragover', {bubbles: true, cancelable: true, dataTransfer: transfer}));
        tree.dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: transfer}));
        source.dispatchEvent(new DragEvent('dragend', {bubbles: true, dataTransfer: transfer}));
    });
    await expect(fileTree(page).locator('[data-path="preamble"]')).toBeVisible();
    const saved = await service(request, 'load');
    expect(saved.workspace.files['preamble/base.typ']).toBe(initial.workspace.files['typst/preamble/base.typ']);
    expect(saved.workspace.files['typst/preamble/base.typ']).toBeUndefined();
    expect(JSON.stringify(saved.workspace.projects)).not.toContain('typst/preamble');
});

test('delete cancellation preserves content; confirmed delete retains a recovery backup', async ({page, request}) => {
    await ready(page);
    await menu(page, 'files', 'typst/presentation.typ', 'Delete…');
    await page.getByRole('button', {name: 'Cancel', exact: true}).click();
    await expect(fileTree(page).locator('[data-path="typst/presentation.typ"]')).toBeVisible();
    const before = await service(request, 'load');
    await menu(page, 'files', 'typst/presentation.typ', 'Delete…');
    await page.getByRole('dialog').getByRole('button', {name: 'Delete', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(fileTree(page).locator('[data-path="typst/presentation.typ"]')).toHaveCount(0);
    const saved = await service(request, 'load');
    expect(saved.workspace.files['typst/presentation.typ']).toBeUndefined();
    const backups = await readdir(join(saved.root, 'backups'));
    let recovered = false;
    for (const name of backups) {
        try {if (await readFile(join(saved.root, 'backups', name, 'files/typst/presentation.typ'), 'utf8') === before.workspace.files['typst/presentation.typ']) recovered = true;} catch {}
    }
    expect(recovered).toBe(true);
});

test('browser imports preserve binary bytes, place files in the targeted folder and keep both names', async ({page, request}) => {
    await ready(page);
    await menu(page, 'files', 'typst/preamble', 'Import files…');
    const upload = page.getByLabel('Import files', {exact: true});
    await upload.setInputFiles([{name: 'base.typ', mimeType: 'text/plain', buffer: Buffer.from('Imported copy')}, {name: 'image.png', mimeType: 'image/png', buffer: Buffer.from([137, 80, 78, 71, 0, 255])}]);
    await page.getByRole('dialog', {name: 'Name already exists', exact: true}).getByRole('button', {name: 'Keep both', exact: true}).click();
    await expect(fileTree(page).locator('[data-path="typst/preamble/image.png"]')).toBeVisible();
    const saved = await service(request, 'load');
    expect(saved.workspace.files['typst/preamble/base.typ']).not.toBe('Imported copy');
    expect(Object.entries(saved.workspace.files).find(([path, value]) => path.startsWith('typst/preamble/base') && value === 'Imported copy')).toBeTruthy();
    expect(saved.workspace.binaryFiles['typst/preamble/image.png']).toMatchObject({size: 6});
    expect(await readFile(join(saved.root, 'library/files/typst/preamble/image.png'))).toEqual(Buffer.from([137, 80, 78, 71, 0, 255]));
});

test('a stale disk revision rejects rename without losing the open draft', async ({page, request}) => {
    await ready(page);
    await editorValue(page, 'source/files/typst/presentation.typ', 'Retain this draft');
    const saved = await service(request, 'load');
    saved.workspace.files['external.txt'] = 'External edit';
    await service(request, 'save', {workspace: saved.workspace, expectedRevision: saved.revision});
    await menu(page, 'files', 'typst/presentation.typ', 'Rename…');
    const input = page.getByRole('textbox', {name: 'Name', exact: true});
    await input.fill('Changed.typ');
    await page.getByRole('dialog').getByRole('button', {name: 'Rename', exact: true}).click();
    await expect(page.getByRole('dialog').getByRole('alert')).toBeVisible();
    expect((await service(request, 'load')).workspace.files['typst/Changed.typ']).toBeUndefined();
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('Retain this draft');
    await expect.poll(async () => (await service(request, 'load')).session?.state?.workspace?.files?.['typst/presentation.typ']).toBe('Retain this draft');
});

test('creating and duplicating projects retains current Details across selection changes', async ({page}) => {
    await ready(page);
    await page.getByRole('textbox', {name: 'Project title', exact: true}).fill('Current unsaved title');
    await page.getByRole('textbox', {name: 'Venue', exact: true}).fill('Current venue');
    await menu(page, 'projects', 'Typst/Presentation.yaml', 'Duplicate…');
    await submitName(page, 'Another talk', 'Duplicate');
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).toHaveValue('Current unsaved title');
    await expect(page.getByRole('textbox', {name: 'Venue', exact: true})).toHaveValue('Current venue');
    await page.getByRole('button', {name: 'New project template', exact: true}).click();
    await submitName(page, 'Blank', 'Create');
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).toHaveValue('');
    await projectTree(page).locator('[data-path="Typst/Presentation.yaml"]').click();
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).toHaveValue('Current unsaved title');
    await expect(page.getByRole('textbox', {name: 'Venue', exact: true})).toHaveValue('Current venue');
});

test('real pointer drag out of a folder moves into the hovered file’s parent without selecting it', async ({page, request}) => {
    await ready(page);
    const source = fileTree(page).locator('[data-path="typst/preamble/base.typ"]');
    const target = fileTree(page).locator('[data-path="typst/presentation.typ"]');
    const start = await source.boundingBox();
    const end = await target.boundingBox();
    expect(start && end).toBeTruthy();
    await page.mouse.move(start!.x + 100, start!.y + start!.height / 2);
    await page.mouse.down();
    await page.mouse.move(end!.x + 100, end!.y + end!.height / 2, {steps: 12});
    await expect(fileTree(page).locator('[data-path="typst/preamble"]')).toHaveClass(/drop-target/);
    await expect(page.locator('.drop-caption')).toContainText('into typst');
    await page.mouse.up();
    await expect(fileTree(page).locator('[data-path="typst/base.typ"]')).toBeVisible();
    const saved = await service(request, 'load');
    expect(saved.workspace.files['typst/base.typ']).toBeDefined();
    expect(saved.workspace.files['typst/preamble/base.typ']).toBeUndefined();
    await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('an interrupted response recovers the committed rename before autosave can restore stale paths', async ({page, request}) => {
    await ready(page);
    await editorValue(page, 'source/files/typst/presentation.typ', 'Latest protected draft');
    let interrupted = false;
    await page.route('**/api/library', async route => {
        const body = route.request().postDataJSON();
        if (body.action !== 'manage' || interrupted) {await route.continue(); return;}
        interrupted = true;
        const response = await route.fetch();
        expect((await response.json()).ok).toBe(true);
        await route.fulfill({status: 503, contentType: 'text/plain', body: 'Simulated lost response'});
    });
    await menu(page, 'files', 'typst/presentation.typ', 'Rename…');
    await submitName(page, 'Recovered.typ', 'Rename');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().file)).toBe('typst/Recovered.typ');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    const recovered = await service(request, 'load');
    expect(recovered.session.state.workspace.files['typst/Recovered.typ']).toBe('Latest protected draft');
    expect(recovered.session.state.workspace.files['typst/presentation.typ']).toBeUndefined();
    expect(recovered.session.baseRevision).toBe(recovered.revision);
    expect(recovered.workspace.files['typst/Recovered.typ']).not.toBe('Latest protected draft');
});

test('an unavailable recovery check pauses edits and stale autosaves until recovery succeeds', async ({page, request}) => {
    await ready(page);
    await editorValue(page, 'source/files/typst/presentation.typ', 'Do not lose these keystrokes');
    let managementFailed = false;
    let failRecovery = true;
    await page.route('**/api/library', async route => {
        const body = route.request().postDataJSON();
        if (body.action === 'manage' && !managementFailed) {
            const response = await route.fetch();
            expect((await response.json()).ok).toBe(true);
            managementFailed = true;
            await route.fulfill({status: 503, body: 'Simulated lost response'});
        } else if (body.action === 'load' && managementFailed && failRecovery) {
            await route.fulfill({status: 503, body: 'Temporarily unavailable'});
        } else await route.continue();
    });
    await menu(page, 'files', 'typst/presentation.typ', 'Rename…');
    await page.getByRole('textbox', {name: 'Name', exact: true}).fill('Protected.typ');
    await page.getByRole('dialog').getByRole('button', {name: 'Rename', exact: true}).click();
    await expect(page.getByRole('button', {name: 'Recover library', exact: true})).toBeVisible();
    await expect(page.locator('.workspace')).toHaveAttribute('inert', '');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    const durable = await service(request, 'load');
    expect(durable.session.state.workspace.files['typst/Protected.typ']).toBe('Do not lose these keystrokes');
    expect(durable.session.state.workspace.files['typst/presentation.typ']).toBeUndefined();
    failRecovery = false;
    await page.getByRole('button', {name: 'Recover library', exact: true}).click();
    await expect(page.locator('.workspace')).not.toHaveAttribute('inert');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/Protected.typ'])).toBe('Do not lose these keystrokes');
    await expect(page.locator('.library-error')).toHaveCount(0);
});
