import {test, expect, type Page, type APIRequestContext} from '@playwright/test';
import {settingsSection} from './settingsFixture';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {resetLibrary} from './libraryFixture';

async function ready(page: Page) {
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getPending())).toBe(false);
}
async function service(request: APIRequestContext, action: string, payload = {}) {
    const health = await request.get('/api/health');
    expect((await health.json()).isolated_tests).toBe(true);
    const response = await request.post('/api/library', {headers: {Origin: new URL(health.url()).origin}, data: {version: 1, action, ...payload}});
    const result = await response.json();
    expect(result.ok, result.error?.message).toBe(true);
    return result.data;
}
async function menu(page: Page, path: string, action: string) {
    await page.getByRole('tree', {name: 'File templates', exact: true}).locator(`[data-path="${path}"]`).click({button: 'right'});
    await page.getByRole('menuitem', {name: action, exact: true}).click();
}
const model = 'source/files/typst/presentation.typ';

test.beforeEach(async ({request}) => resetLibrary(request));

test('delete undo restores separate saved bytes and draft; redo preserves later changes for another undo', async ({page, request}) => {
    await ready(page);
    const original = (await service(request, 'load')).workspace.files['typst/presentation.typ'];
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).setValue('unsaved draft'), model);
    await menu(page, 'typst/presentation.typ', 'Delete…');
    await page.getByRole('dialog').getByRole('button', {name: 'Delete', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(true));
    let saved = await service(request, 'load');
    expect(saved.workspace.files['typst/presentation.typ']).toBe(original);
    expect(saved.session.state.workspace.files['typst/presentation.typ']).toBe('unsaved draft');
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).setValue('newer draft'), model);
    // An intervening edit invalidates Redo, so a later undo cannot destroy it.
    await expect(page.getByRole('button', {name: 'Redo library change', exact: true})).toBeDisabled();
    await menu(page, 'typst/presentation.typ', 'Delete…');
    await page.getByRole('dialog').getByRole('button', {name: 'Delete', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(true));
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(false));
    expect((await service(request, 'load')).workspace.files['typst/presentation.typ']).toBeUndefined();
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(true));
    saved = await service(request, 'load');
    expect(saved.session.state.workspace.files['typst/presentation.typ']).toBe('newer draft');
    expect(saved.workspace.files['typst/presentation.typ']).toBe(original);
});

test('token history restores add edit rename delete without discarding an unrelated editor model', async ({page}) => {
    await ready(page);
    await page.evaluate(key => { (window as any).__keptModel = (window as any).__makeprojectEditors.get(key).getModel(); }, model);
    await page.evaluate(async () => {
        const app = (window as any).__MAKEPROJECT_LAB__;
        const set = (tokens: unknown) => app.updateTokens({...app.getState().settings, custom_tokens: tokens});
        set({email: {type: 'text', value: 'first'}});
    });
    await page.evaluate(() => {const app = (window as any).__MAKEPROJECT_LAB__; app.updateTokens({...app.getState().settings, custom_tokens: {email: {type: 'text', value: 'second'}}});});
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(true));
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens.email.value)).toBe('first');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(false));
    await page.evaluate(() => {const app = (window as any).__MAKEPROJECT_LAB__; app.updateTokens({...app.getState().settings, custom_tokens: {contact: {type: 'text', value: 'second'}}});});
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(true));
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens)).toEqual({email: {type: 'text', value: 'second'}});
    await page.evaluate(() => {const app = (window as any).__MAKEPROJECT_LAB__; app.updateTokens({...app.getState().settings, custom_tokens: {}});});
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(true));
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens.email.value)).toBe('second');
    expect(await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getModel() === (window as any).__keptModel, model)).toBe(true);
});

test('Move to is keyboard accessible and refactors references when moving a folder to root', async ({page, request}) => {
    await ready(page);
    await menu(page, 'typst/preamble', 'Move to…');
    await expect(page.getByRole('textbox', {name: 'Find destination folder'})).toBeFocused();
    const destination = page.getByRole('listbox', {name: 'Destination folder'});
    await destination.focus();
    await destination.press('Home');
    await page.getByRole('dialog').getByRole('button', {name: 'Move', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    const saved = await service(request, 'load');
    expect(saved.workspace.files['preamble/base.typ']).toBeDefined();
    expect(saved.workspace.files['typst/preamble/base.typ']).toBeUndefined();
    expect(JSON.stringify(saved.workspace.projects)).not.toContain('typst/preamble');
});

test('external changes prompt a non-destructive reload with dirty cancellation', async ({page, request}) => {
    await ready(page);
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).setValue('keep open draft'), model);
    const saved = await service(request, 'load');
    saved.workspace.files['outside.txt'] = 'External';
    await service(request, 'save', {workspace: saved.workspace, expectedRevision: saved.revision});
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.checkExternal());
    await expect(page.getByText('Templates changed outside MakeProject. Your open edits are preserved.')).toBeVisible();
    await page.getByRole('button', {name: 'Reload templates…', exact: true}).click();
    await page.getByRole('dialog').getByRole('button', {name: 'Cancel', exact: true}).click();
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('keep open draft');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('reload'));
    await page.getByRole('dialog').getByRole('button', {name: 'Discard drafts and reload'}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['outside.txt'])).toBe('External');
});

test('update preparation saves final drafts, freezes new edits, and can resume after a failure', async ({page, request}) => {
    await ready(page);
    await page.evaluate(async key => {
        const app = (window as any).__MAKEPROJECT_LAB__;
        (window as any).__makeprojectEditors.get(key).setValue('last keystroke');
    }, model);
    await page.evaluate(async () => { (window as any).__resume = await (window as any).__MAKEPROJECT_LAB__.prepareForInstall(true); });
    const saved = await service(request, 'load');
    expect(saved.workspace.files['typst/presentation.typ']).toBe('last keystroke');
    expect(saved.session.dirty).toBe(false);
    await page.evaluate(() => {const app = (window as any).__MAKEPROJECT_LAB__; const state = app.getState(); state.workspace.files['blocked.txt'] = 'should not enter'; app.setWorkspace(state.workspace);});
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['blocked.txt'])).toBeUndefined();
    await page.evaluate(() => (window as any).__resume());
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).setValue('after failure'), model);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.save());
    expect((await service(request, 'load')).workspace.files['typst/presentation.typ']).toBe('after failure');
});

test('a binary larger than the former bridge limit imports as a descriptor and survives save/reload', async ({page, request}) => {
    await ready(page);
    await menu(page, 'assets', 'Import files…');
    const content = Buffer.alloc(20 * 1024 * 1024, 177);
    content[0] = 0;
    await page.getByLabel('Import files', {exact: true}).setInputFiles({name: 'large.dat', mimeType: 'application/octet-stream', buffer: content});
    await expect(page.getByRole('tree', {name: 'File templates', exact: true}).locator('[data-path="assets/large.dat"]')).toBeVisible();
    const saved = await service(request, 'load');
    expect(saved.workspace.binaryFiles['assets/large.dat']).toMatchObject({size: content.length});
    expect(JSON.stringify(saved.workspace).length).toBeLessThan(20000);
    expect(await readFile(join(saved.root, 'library', 'files', 'assets', 'large.dat'))).toEqual(content);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.save());
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.binaryFiles['assets/large.dat'].size)).toBe(content.length);
});

test('update menu explains channel configuration and keeps dated release notes accessible', async ({page}) => {
    await ready(page);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('updates'));
    await expect(page.getByRole('dialog', {name: 'Application updates'})).toBeVisible();
    await expect(page.getByText('Updates are not configured', {exact: true})).toBeVisible();
    await page.getByRole('button', {name: 'What’s new', exact: true}).click();
    await expect(page.getByRole('dialog', {name: 'What’s new'}).locator('.release-date').first()).toBeVisible();
});


test('explicit PyQt import adopts portable preferences and preserves them on reopening', async ({page, request}) => {
    await ready(page);
    const before = await service(request, 'load');
    // Backend tests separately verify reading the original preferences. This
    // boundary fixture avoids touching or importing the actual user library.
    await page.route('**/api/library', async route => {
        const payload = route.request().postDataJSON();
        if (payload?.action !== 'import_production') return route.continue();
        await route.fulfill({json: {ok: true, data: {...before, session: null, imported: true,
            uiPreferences: {appearance: 'light', fontSize: 28, uiFontSize: 15, defaultDestination: '/private/tmp'}}}});
    });
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Library');
    await page.getByRole('button', {name: 'Import a copy…', exact: true}).click();
    await page.getByRole('dialog').getByRole('button', {name: 'Import copy', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    expect(await page.evaluate(() => {const s = (window as any).__MAKEPROJECT_LAB__.getState(); return [s.appearance, s.fontSize, s.uiFontSize, s.defaultDestination];})).toEqual(['light', 28, 15, '/private/tmp']);
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().fontSize)).toBe(28);
});

test('a stale revision refuses update preparation and unfreezes editable drafts', async ({page, request}) => {
    await ready(page);
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).setValue('retained draft'), model);
    const saved = await service(request, 'load');
    saved.workspace.files['external.txt'] = 'external edit';
    await service(request, 'save', {workspace: saved.workspace, expectedRevision: saved.revision});
    const failure = await page.evaluate(async () => {try {await (window as any).__MAKEPROJECT_LAB__.prepareForInstall(true); return '';} catch (reason) {return String(reason);}});
    expect(failure).toContain('changed');
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).setValue('still editable'), model);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['typst/presentation.typ'])).toBe('still editable');
    expect((await service(request, 'load')).workspace.files['external.txt']).toBe('external edit');
});
