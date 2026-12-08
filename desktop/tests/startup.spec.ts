import {expect, test, type APIRequestContext, type Page} from '@playwright/test';
import {settingsSection} from './settingsFixture';
import {DEFAULT_SETTINGS, DEFAULT_STATE} from '../src/workspaceState';
import type {LibrarySnapshot} from '../src/serviceTypes';
import {resetLibrary} from './libraryFixture';

const projectPath = 'Startup Check.yaml';
const filePath = 'startup.txt';
const projectSource = '- file: startup.txt\n  template: startup.txt\n';
const fileSource = 'Saved startup source {mp:title} / {mp.py: 6 * 7}\n';
const projectKey = `source/projects/${projectPath}`;
const fileKey = `source/files/${filePath}`;
const outputKey = `preview/output/${filePath}`;

async function call(request: APIRequestContext, action: string, payload: Record<string, unknown> = {}): Promise<LibrarySnapshot> {
    const health = await request.get('/api/health');
    expect((await health.json()).isolated_tests, 'Startup tests require a disposable library').toBe(true);
    const response = await request.post('/api/library', {
        headers: {Origin: new URL(health.url()).origin},
        data: {version: 1, action, ...payload},
    });
    expect(response.ok()).toBe(true);
    const result = await response.json();
    expect(result.ok, result.error?.message).toBe(true);
    return result.data;
}

async function seedSavedLibrary(request: APIRequestContext) {
    await resetLibrary(request);
    const snapshot = await call(request, 'load');
    const saved = await call(request, 'save', {
        expectedRevision: snapshot.revision,
        workspace: {projects: {[projectPath]: projectSource}, files: {[filePath]: fileSource}, folders: [], projectFolders: [], binaryFiles: {}},
        settings: DEFAULT_SETTINGS,
    });
    await call(request, 'session', {state: {
        version: 1,
        baseRevision: saved.revision,
        dirty: false,
        state: {...structuredClone(DEFAULT_STATE), workspace: saved.workspace, settings: saved.settings,
            project: projectPath, file: filePath, title: 'Loaded library', tokens: {}, projectDetails: {}},
    }});
}

async function editorValue(page: Page, key: string) {
    return page.evaluate(key => (window as any).__makeprojectEditors?.get(key)?.getValue(), key);
}

async function expectNoSourceEditors(page: Page) {
    await expect(page.locator('.workspace .monaco-editor')).toHaveCount(0);
    expect(await page.evaluate(() => [...((window as any).__makeprojectEditors?.keys() || [])]
        .filter((key: string) => key.startsWith('source/projects/') || key.startsWith('source/files/') || key.startsWith('preview/output/')))).toEqual([]);
    await expect(page.getByRole('button', {name: 'Save templates', exact: true, includeHidden: true})).toBeDisabled();
    await expect(page.getByRole('button', {name: 'Generate project…', exact: true, includeHidden: true})).toBeDisabled();
}

async function expectSavedLibrary(page: Page) {
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => editorValue(page, projectKey)).toBe(projectSource);
    await expect.poll(() => editorValue(page, fileKey)).toBe(fileSource);
    await expect.poll(() => editorValue(page, outputKey)).toBe('Saved startup source Loaded library / 42\n');
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).toHaveValue('Loaded library');
    await expect(page.locator('.library-error')).toHaveCount(0);
}

test.beforeEach(async ({request}) => {await seedSavedLibrary(request);});

test('delayed startup waits for the saved library before creating editors or evaluating sample content', async ({page}) => {
    let releaseLoad!: () => void;
    const gate = new Promise<void>(resolve => {releaseLoad = resolve;});
    let loadRequested = false;
    let previewRequests = 0;
    page.on('request', request => {if (new URL(request.url()).pathname === '/api/preview') previewRequests++;});
    await page.route('**/api/library', async route => {
        if (route.request().postDataJSON()?.action === 'load') {
            loadRequested = true;
            await gate;
        }
        await route.continue();
    });
    try {
        await page.goto('/');
        await expect.poll(() => loadRequested).toBe(true);
        await expect(page.getByTestId('app')).toBeVisible();
        await expect(page.getByRole('status').filter({hasText: 'Opening your library…'})).toBeVisible();
        expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(false);
        await expectNoSourceEditors(page);
        expect(previewRequests).toBe(0);
    } finally {
        releaseLoad();
    }
    await expectSavedLibrary(page);
    await expect(page.getByText('Opening your library…', {exact: true})).toHaveCount(0);
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).setValue('Updated source {mp.py: 7 * 7}\n'), fileKey);
    await expect.poll(() => editorValue(page, outputKey)).toBe('Updated source 49\n');
});

test('a failed initial load offers Settings and retry without editable default templates', async ({page}) => {
    let failLoad = true;
    await page.route('**/api/library', async route => {
        if (failLoad && route.request().postDataJSON()?.action === 'load') {
            await route.fulfill({contentType: 'application/json', body: JSON.stringify({
                version: 1, ok: false,
                error: {code: 'STARTUP_TEST_FAILURE', message: 'The test library is temporarily unavailable.'},
            })});
        } else await route.continue();
    });
    await page.goto('/');
    await expect(page.getByRole('alert')).toContainText('The test library is temporarily unavailable.');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(false);
    await expectNoSourceEditors(page);

    await page.getByRole('button', {name: 'Locate library…', exact: true}).click();
    const settings = page.getByRole('dialog', {name: 'Settings', exact: true});
    await expect(settings).toBeVisible();
    await settingsSection(page, 'Library');
    await expect(settings.getByRole('textbox', {name: 'Library folder', exact: true})).toBeEnabled();
    await expectNoSourceEditors(page);
    await settings.getByRole('button', {name: 'Done', exact: true}).click();
    await expect(settings).toHaveCount(0);

    failLoad = false;
    await page.getByRole('button', {name: 'Retry', exact: true}).click();
    await expectSavedLibrary(page);
});

test('an editor initialization failure offers reload and preserves the saved library', async ({page, request}) => {
    await page.addInitScript(() => {
        const marker = 'makeproject-startup-test-observer-failed';
        // Fail a normal browser API once, scoped to our YAML editor host. This
        // exercises React's real error boundary without production test hooks
        // or depending on Monaco's internal class names and implementation.
        if (sessionStorage.getItem(marker)) return;
        const observe = ResizeObserver.prototype.observe;
        ResizeObserver.prototype.observe = function (target: Element, options?: ResizeObserverOptions) {
            if (target.closest('[data-testid="yaml-editor"]')) {
                sessionStorage.setItem(marker, 'true');
                ResizeObserver.prototype.observe = observe;
                throw new Error('Injected editor initialization failure');
            }
            return observe.call(this, target, options);
        };
    });
    await page.goto('/');
    await expect(page.locator('.startup-error[role="alert"]')).toContainText('MakeProject couldn’t open the interface.');
    expect(await page.evaluate(() => sessionStorage.getItem('makeproject-startup-test-observer-failed'))).toBe('true');
    await expect(page.getByRole('button', {name: 'Reload interface', exact: true})).toBeVisible();
    const saved = await call(request, 'load');
    expect(saved.workspace.projects).toEqual({[projectPath]: projectSource});
    expect(saved.workspace.files).toEqual({[filePath]: fileSource});

    await page.getByRole('button', {name: 'Reload interface', exact: true}).click();
    await expectSavedLibrary(page);
    await expect(page.locator('.startup-error')).toHaveCount(0);
});
