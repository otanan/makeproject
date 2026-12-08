import {expect, test, type Page} from '@playwright/test';
import {DEFAULT_STATE} from '../src/workspaceState';
import type {LibrarySnapshot, MigrationStatus} from '../src/serviceTypes';
import {resetLibrary} from './libraryFixture';

const migratedWorkspace = {
    projects: {'My project.yaml': '- file: hello.txt\n  content: Hello\n'},
    files: {'personal.txt': 'My original template'}, folders: [], projectFolders: [], binaryFiles: {},
};
const snapshot: LibrarySnapshot = {
    workspace: migratedWorkspace, revision: 'migrated-revision', root: '/private/tmp/test-migrated-library', imported: true,
    settings: DEFAULT_STATE.settings,
    location: {root: '/private/tmp/test-migrated-library', defaultRoot: '/private/tmp/test-migrated-library', configured: '', token: 'migrated-location'},
    session: {version: 1, baseRevision: 'migrated-revision', dirty: true, state: {
        ...structuredClone(DEFAULT_STATE), workspace: {...migratedWorkspace, files: {'personal.txt': 'Recovered unsaved draft'}},
        project: 'My project.yaml', file: 'personal.txt', title: 'Personal title', appearance: 'light', fontSize: 17,
    }},
};
const migrationStatus: MigrationStatus = {
    required: true, destination: '/private/tmp/test-migrated-library', recommended: 'lab', candidates: [
        {id: 'lab', label: 'MakeProject Lab', projects: 12, files: 40, tokens: 9, fingerprint: 'lab-fingerprint', paths: {library: '/private/tmp/old-lab'}, warnings: ['An unsaved draft will be recovered.']},
        {id: 'pyqt', label: 'MakeProject 2', projects: 10, files: 30, tokens: 6, fingerprint: 'pyqt-fingerprint', paths: {projects: '/private/tmp/old-projects', files: '/private/tmp/old-files'}, warnings: []},
    ],
};

async function migrationFixture(page: Page, {fail = false, unavailable = false} = {}) {
    const calls: Record<string, any>[] = [];
    let shouldFail = fail;
    let migrated = false;
    const status = structuredClone(migrationStatus);
    if (unavailable) status.candidates.forEach(item => {item.error = 'This source could not be read.';});
    await page.route('**/api/library', async route => {
        const request = route.request().postDataJSON();
        calls.push(request);
        let data: unknown = {};
        if (request.action === 'migration_status') data = {...status, required: !migrated};
        else if (request.action === 'migrate_legacy') {
            if (shouldFail) {
                await route.fulfill({json: {ok: false, error: {code: 'MIGRATION_FAILED', message: 'The source changed. Retry the scan before copying.'}}});
                return;
            }
            migrated = true;
            data = snapshot;
        } else if (request.action === 'load') data = snapshot;
        else if (request.action === 'get_location') data = snapshot.location;
        else if (request.action === 'revision') data = {revision: snapshot.revision};
        await route.fulfill({json: {ok: true, data}});
    });
    return {calls, recover: () => {shouldFail = false;}};
}

test('first launch reviews the Lab library and restores the chosen draft before opening editors', async ({page}) => {
    const {calls} = await migrationFixture(page);
    await page.goto('/');
    const dialog = page.getByRole('dialog', {name: 'Welcome to MakeProject 3'});
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole('radio', {name: /MakeProject Lab/})).toBeChecked();
    await expect(dialog).toContainText('12 project templates · 40 file templates · 9 custom tokens');
    await expect(dialog).toContainText('/private/tmp/old-projects');
    await page.screenshot({path: '_AI/production-migration-dark.png'});
    await page.emulateMedia({colorScheme: 'light'});
    await page.screenshot({path: '_AI/production-migration-light.png'});
    await page.emulateMedia({colorScheme: 'dark'});
    await expect(page.locator('.workspace .monaco-editor')).toHaveCount(0);
    expect(calls.some(call => call.action === 'load')).toBe(false);
    await page.keyboard.press('Escape');
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', {name: 'Copy and continue'}).click();
    await expect(dialog).toHaveCount(0);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    const migrated = calls.find(call => call.action === 'migrate_legacy');
    expect(migrated).toMatchObject({source: 'lab', fingerprint: 'lab-fingerprint', expectedLocation: ''});
    expect(migrated.seed).toBeUndefined();
    const state = await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState());
    expect(state.workspace.files['personal.txt']).toBe('Recovered unsaved draft');
    expect(state.appearance).toBe('light');
    expect(state.fontSize).toBe(17);
    await expect(page.locator('.save-status')).toContainText('Unsaved changes');
});

test('a failed migration retains recovery controls and never opens or seeds a sample library', async ({page}) => {
    const fixture = await migrationFixture(page, {fail: true});
    await page.goto('/');
    const dialog = page.getByRole('dialog', {name: 'Welcome to MakeProject 3'});
    await dialog.getByRole('radio', {name: /MakeProject 2/}).check();
    await dialog.getByRole('button', {name: 'Copy and continue'}).click();
    await expect(dialog.getByRole('alert')).toContainText('The source changed');
    await expect(dialog.getByRole('button', {name: 'Retry scan'})).toBeEnabled();
    await expect(page.locator('.workspace .monaco-editor')).toHaveCount(0);
    expect(fixture.calls.filter(call => call.action === 'migrate_legacy').map(call => call.source)).toEqual(['pyqt']);
    expect(fixture.calls.some(call => call.action === 'load')).toBe(false);
    fixture.recover();
    await dialog.getByRole('button', {name: 'Retry scan'}).click();
    await expect(dialog.getByRole('alert')).toHaveCount(0);
    await dialog.getByRole('button', {name: 'Copy and continue'}).click();
    await expect(dialog).toHaveCount(0);
});

test('unreadable sources stay visible and creating a new library requires a separate explicit action', async ({page}) => {
    const {calls} = await migrationFixture(page, {unavailable: true});
    await page.goto('/');
    const dialog = page.getByRole('dialog', {name: 'Welcome to MakeProject 3'});
    await expect(dialog.getByRole('radio', {name: /MakeProject Lab/})).toBeDisabled();
    const fresh = dialog.getByRole('radio', {name: 'Start a new library', exact: false});
    await expect(fresh).not.toBeChecked();
    await expect(dialog.getByRole('button', {name: 'Copy and continue'})).toBeDisabled();
    expect(calls.some(call => call.action === 'migrate_legacy' || call.action === 'load')).toBe(false);
    await fresh.check();
    await dialog.getByRole('button', {name: 'Create library'}).click();
    await expect(dialog).toHaveCount(0);
    expect(calls.find(call => call.action === 'migrate_legacy')).toMatchObject({source: 'fresh', seed: DEFAULT_STATE.workspace});
});

test('ordinary MakeProject hides Lab labels and performance demos while keeping Help and public updates', async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(page.locator('.prototype-label, .runtime-label, .library-caption')).toHaveCount(0);
    await expect(page.locator('.statusbar')).not.toContainText(/Preview \d+ ms/);
    await page.getByRole('button', {name: 'Help', exact: true}).click();
    const dialog = page.getByRole('dialog', {name: 'MakeProject help'});
    await expect(dialog).toBeVisible();
    await expect(dialog).not.toContainText(/\bLab\b|WebKit|Tauri|browser preview/i);
    await expect(dialog.getByRole('button', {name: '10,000-line editor'})).toHaveCount(0);
    await dialog.getByRole('button', {name: /What.s new/}).click();
    await expect(page.getByRole('dialog', {name: /What.s new/})).toContainText('Installed 3.0.0');
});

test('compatibility packages keep startup, dialogs and library edits usable without newer WebKit APIs', async ({page, request}) => {
    await resetLibrary(request);
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.addInitScript(() => {
        delete (window as any).structuredClone;
        delete (Array.prototype as any).at;
        delete (Object as any).hasOwn;
        delete (HTMLElement.prototype as any).inert;
        delete (HTMLDialogElement.prototype as any).showModal;
        delete (HTMLDialogElement.prototype as any).close;
        Object.defineProperty(crypto, 'randomUUID', {configurable: true, value: undefined});
    });
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    const settings = page.getByRole('dialog', {name: 'Settings', exact: true});
    await expect(settings).toBeVisible();
    await expect(page.locator('dialog + .backdrop')).toHaveCount(1);
    await settings.getByRole('button', {name: 'Light', exact: true}).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.keyboard.press('Escape');
    await expect(settings).toHaveCount(0);
    await page.getByRole('button', {name: 'New project template', exact: true}).click();
    const create = page.getByRole('dialog', {name: 'New project template', exact: true});
    await create.getByRole('textbox', {name: 'Name', exact: true}).fill('Compatibility check');
    await create.getByRole('button', {name: 'Create', exact: true}).click();
    await expect(create).toHaveCount(0);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().project)).toBe('Compatibility check.yaml');
    expect(errors).toEqual([]);
});


test('native close can exit the migration chooser but waits while a library copy is active', async ({page}) => {
    const fixture = await migrationFixture(page);
    await page.goto('/');
    await expect(page.getByRole('dialog', {name: 'Welcome to MakeProject 3'})).toBeVisible();
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('close'));
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getCloseAllowed())).toBe(true);
    expect(fixture.calls.some(call => call.action === 'migrate_legacy' || call.action === 'session')).toBe(false);
    await expect(page.getByText('Finish or cancel naming the token before closing.')).toHaveCount(0);

    await page.reload();
    const dialog = page.getByRole('dialog', {name: 'Welcome to MakeProject 3'});
    await expect(dialog).toBeVisible();
    let release!: () => void;
    const pending = new Promise<void>(resolve => {release = resolve;});
    await page.route('**/api/library', async route => {
        if (route.request().postDataJSON().action === 'migrate_legacy') await pending;
        await route.fallback();
    });
    await dialog.getByRole('button', {name: 'Copy and continue'}).click();
    await expect(dialog.getByRole('button', {name: 'Preparing library…'})).toBeDisabled();
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('close'));
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getCloseAllowed())).toBe(false);
    await expect(dialog).toBeVisible();
    release();
    await expect(dialog).toHaveCount(0);
});


test('older WebKit without WeakRef shows an update explanation before loading or migrating a library', async ({page}) => {
    const calls: string[] = [];
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('request', request => {if (new URL(request.url()).pathname === '/api/library') calls.push(request.postDataJSON()?.action);});
    await page.addInitScript(() => {delete (window as any).WeakRef;});
    await page.goto('/');
    await expect(page.getByRole('heading', {name: 'An update is needed to use MakeProject.'})).toBeVisible();
    await expect(page.getByRole('alert')).toContainText('Safari 14.1 or newer');
    await expect(page.getByRole('button', {name: 'Quit MakeProject'})).toBeVisible();
    await expect(page.locator('.monaco-editor')).toHaveCount(0);
    expect(calls).toEqual([]);
    expect(errors).toEqual([]);
});
