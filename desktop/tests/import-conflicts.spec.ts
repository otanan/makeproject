import {expect, test, type APIRequestContext, type Page} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {resetLibrary} from './libraryFixture';
import {settingsSection} from './settingsFixture';

type Upload = {name: string; mimeType: string; buffer: Buffer};
const textFile = (name: string, text: string): Upload => ({name, mimeType: 'text/plain', buffer: Buffer.from(text)});
const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><path d="M0 0L20 20"/></svg>\n';
const fileTree = (page: Page) => page.getByRole('tree', {name: 'File templates', exact: true});
const names = (workspace: any): string[] => [...Object.keys(workspace.files), ...Object.keys(workspace.binaryFiles || {})].sort();

async function service(request: APIRequestContext, action = 'load', payload: Record<string, unknown> = {}) {
    const healthResponse = await request.get('/api/health');
    const health = await healthResponse.json();
    expect(health.isolated_tests, 'Never use a real library for import tests').toBe(true);
    expect(health.library_data_dir).toMatch(/^(\/private)?\/tmp\//);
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
}

async function upload(page: Page, folder: string, files: Upload[]) {
    await fileTree(page).locator(`[data-path="${folder}"]`).click({button: 'right'});
    await page.getByRole('menuitem', {name: 'Import files…', exact: true}).click();
    await page.getByLabel('Import files', {exact: true}).setInputFiles(files);
}

async function drop(page: Page, folder: string, files: Upload[]) {
    const transfer = await page.evaluateHandle(files => {
        const transfer = new DataTransfer();
        for (const file of files) transfer.items.add(new File([new Uint8Array(file.bytes)], file.name, {type: file.mimeType}));
        return transfer;
    }, files.map(file => ({name: file.name, mimeType: file.mimeType, bytes: [...file.buffer]})));
    const row = fileTree(page).locator(`[data-path="${folder}"]`);
    await row.dispatchEvent('dragover', {dataTransfer: transfer});
    await row.dispatchEvent('drop', {dataTransfer: transfer});
    await transfer.dispose();
}

async function completed(page: Page) {
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.locator('.save-status')).not.toContainText('Updating library');
}

test.beforeEach(async ({request}) => {await resetLibrary(request);});

test('dropping an existing SVG asks before replacing the same path, without a numbered copy', async ({page, request}) => {
    await ready(page);
    const before = await service(request);
    await drop(page, 'assets', [{name: 'project-mark.svg', mimeType: 'image/svg+xml', buffer: Buffer.from(svg)}]);
    const dialog = page.getByRole('dialog', {name: 'Name already exists', exact: true});
    await expect(dialog).toContainText('assets/project-mark.svg');
    await expect(dialog.getByRole('button', {name: 'Cancel', exact: true})).toBeVisible();
    await expect(dialog.getByRole('button', {name: 'Keep both', exact: true})).toBeVisible();
    await expect(dialog.getByRole('button', {name: 'Overwrite', exact: true})).toBeVisible();
    const reviewing = await service(request);
    expect(reviewing.revision).toBe(before.revision);
    expect(reviewing.workspace).toEqual(before.workspace);
    await dialog.getByRole('button', {name: 'Overwrite', exact: true}).click();
    await completed(page);
    const after = await service(request);
    expect(names(after.workspace)).toEqual(names(before.workspace));
    expect(await readFile(join(after.root, 'library/files/assets/project-mark.svg'), 'utf8')).toBe(svg);
    expect(names(after.workspace)).not.toContain('assets/project-mark (2).svg');
    await expect(fileTree(page).locator('[data-path="assets/project-mark.svg"]')).toHaveCount(1);
});

test('Keep both preserves the original and finds the next available numbered name', async ({page, request}) => {
    await ready(page);
    const before = await service(request);
    const original = await readFile(join(before.root, 'library/files/assets/project-mark.svg'));
    for (const number of [2, 3]) {
        await upload(page, 'assets', [{name: 'project-mark.svg', mimeType: 'image/svg+xml', buffer: Buffer.from(svg + `<!-- ${number} -->`)}]);
        await page.getByRole('dialog', {name: 'Name already exists', exact: true}).getByRole('button', {name: 'Keep both', exact: true}).click();
        await completed(page);
        const saved = await service(request);
        expect(await readFile(join(saved.root, `library/files/assets/project-mark (${number}).svg`), 'utf8')).toBe(svg + `<!-- ${number} -->`);
    }
    expect(await readFile(join(before.root, 'library/files/assets/project-mark.svg'))).toEqual(original);
});

test('Cancel abandons the whole dropped batch and preserves unsaved edits', async ({page, request}) => {
    await ready(page);
    await page.evaluate(() => (window as any).__makeprojectEditors.get('source/files/typst/presentation.typ').setValue('An unsaved template draft'));
    const before = await service(request);
    let importsCommitted = 0;
    page.on('request', request => {
        if (new URL(request.url()).pathname !== '/api/library' || request.method() !== 'POST') return;
        const payload = request.postDataJSON();
        if (payload.action === 'manage' && payload.operation?.kind?.startsWith('import_')) importsCommitted++;
    });
    await drop(page, 'assets', [textFile('project-mark.svg', svg), textFile('new-notes.txt', 'Do not import when cancelled')]);
    await page.getByRole('dialog').getByRole('button', {name: 'Cancel', exact: true}).click();
    await completed(page);
    const after = await service(request);
    expect(importsCommitted).toBe(0);
    expect(after.revision).toBe(before.revision);
    expect(after.workspace).toEqual(before.workspace);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('An unsaved template draft');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
});

test('Overwrite refreshes the active source while preserving unrelated template and preamble drafts', async ({page, request}) => {
    await ready(page);
    const before = await service(request);
    await page.evaluate(() => {
        const editors = (window as any).__makeprojectEditors;
        editors.get('source/files/typst/presentation.typ').setValue('Replace this unsaved file draft');
        const project = editors.get('source/projects/Typst/Presentation.yaml');
        project.setValue('# Unrelated draft must survive\n' + project.getValue());
    });
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Python');
    await page.evaluate(() => (window as any).__makeprojectEditors.get('source/settings/preamble.py').setValue('shared_helper = 42'));
    await page.getByRole('dialog', {name: 'Settings', exact: true}).getByRole('button', {name: 'Done', exact: true}).click();
    await upload(page, 'typst', [textFile('presentation.typ', '// Imported replacement\n= New source')]);
    await page.getByRole('dialog', {name: 'Name already exists', exact: true}).getByRole('button', {name: 'Overwrite', exact: true}).click();
    await completed(page);
    const after = await service(request);
    expect(after.workspace.files['typst/presentation.typ']).toBe('// Imported replacement\n= New source');
    expect(after.workspace.projects).toEqual(before.workspace.projects);
    expect(after.settings.python_preamble).toBe(before.settings.python_preamble);
    const draft = await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState());
    expect(draft.workspace.projects['Typst/Presentation.yaml']).toBe('# Unrelated draft must survive\n' + before.workspace.projects['Typst/Presentation.yaml']);
    expect(draft.settings.python_preamble).toBe('shared_helper = 42');
    expect(draft.workspace.files['typst/presentation.typ']).toBe('// Imported replacement\n= New source');
    expect(await page.evaluate(() => (window as any).__makeprojectEditors.get('source/files/typst/presentation.typ').getValue())).toBe('// Imported replacement\n= New source');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
});

test('a batch requires every conflict choice and supports mixed overwrite and keep-both decisions', async ({page, request}) => {
    await ready(page);
    const before = await service(request);
    await upload(page, 'typst/preamble', [textFile('base.typ', '#let replacement = true'), textFile('colors.typ', '#let new-colors = ()'), textFile('extra.txt', 'A new file')]);
    const dialog = page.getByRole('dialog', {name: 'Import conflicts', exact: true});
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole('button', {name: 'Continue', exact: true})).toBeDisabled();
    await dialog.getByRole('combobox', {name: 'Action for typst/preamble/base.typ', exact: true}).selectOption('overwrite');
    await expect(dialog.getByRole('button', {name: 'Continue', exact: true})).toBeDisabled();
    await dialog.getByRole('combobox', {name: 'Action for typst/preamble/colors.typ', exact: true}).selectOption('keep-both');
    expect((await service(request)).revision).toBe(before.revision);
    await dialog.getByRole('button', {name: 'Continue', exact: true}).click();
    await completed(page);
    const after = await service(request);
    expect(after.workspace.files['typst/preamble/base.typ']).toBe('#let replacement = true');
    expect(after.workspace.files['typst/preamble/colors.typ']).toBe(before.workspace.files['typst/preamble/colors.typ']);
    expect(after.workspace.files['typst/preamble/colors (2).typ']).toBe('#let new-colors = ()');
    expect(after.workspace.files['typst/preamble/extra.txt']).toBe('A new file');
});

test('a new dropped file imports directly into its target folder without a conflict dialog', async ({page, request}) => {
    await ready(page);
    const png = Buffer.from([137, 80, 78, 71, 13, 10, 0, 255, 128]);
    await drop(page, 'assets', [{name: 'new-image.png', mimeType: 'image/png', buffer: png}]);
    await expect(fileTree(page).locator('[data-path="assets/new-image.png"]')).toBeVisible();
    await completed(page);
    const after = await service(request);
    expect(await readFile(join(after.root, 'library/files/assets/new-image.png'))).toEqual(png);
    expect(names(after.workspace)).not.toContain('new-image.png');
});

test('a failed overwrite retains the conflict dialog and can be retried without losing the original', async ({page, request}) => {
    await ready(page);
    const before = await service(request);
    let failed = false;
    await page.route('**/api/library', async route => {
        const payload = route.request().postDataJSON();
        if (!failed && payload.action === 'manage' && payload.operation?.kind === 'import_entries') {
            failed = true;
            await route.fulfill({json: {version: 1, ok: false, error: {code: 'IO_ERROR', message: 'Import fixture: disk unavailable'}}});
        } else await route.continue();
    });
    await upload(page, 'assets', [textFile('project-mark.svg', svg)]);
    const dialog = page.getByRole('dialog', {name: 'Name already exists', exact: true});
    await dialog.getByRole('button', {name: 'Overwrite', exact: true}).click();
    await expect(dialog.getByRole('alert')).toContainText('Import fixture: disk unavailable');
    expect((await service(request)).workspace).toEqual(before.workspace);
    await dialog.getByRole('button', {name: 'Overwrite', exact: true}).click();
    await completed(page);
    const after = await service(request);
    expect(await readFile(join(after.root, 'library/files/assets/project-mark.svg'), 'utf8')).toBe(svg);
    expect(names(after.workspace)).toEqual(names(before.workspace));
});
