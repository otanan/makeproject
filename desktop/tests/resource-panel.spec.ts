import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';

const minimize = (page: Page) => page.getByRole('button', {name: 'Minimize resource panel', exact: true});
const expand = (page: Page) => page.getByRole('button', {name: 'Expand resource panel', exact: true});
const content = (page: Page) => page.locator('#resource-content');
const projectKey = 'source/projects/Typst/Presentation.yaml';

async function ready(page: Page) {
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getPending())).toBe(false);
    await expect(minimize(page)).toBeVisible();
}

async function settledEditor(page: Page, key: string) {
    await expect.poll(() => page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        const host = editor?.getDomNode()?.parentElement;
        const layout = editor?.getLayoutInfo();
        return !!host && host.clientWidth > 0 && host.clientHeight > 0 && layout
            && Math.abs(layout.width - host.clientWidth) <= 1
            && Math.abs(layout.height - host.clientHeight) <= 1;
    }, key)).toBe(true);
}

test.beforeEach(async ({request}) => {await resetLibrary(request);});

for (const resource of ['files', 'tokens'] as const) {
    test(`minimizing ${resource} preserves its editor instance, edits, undo, cursor, scroll and search`, async ({page}) => {
        await ready(page);
        const key = resource === 'files' ? 'source/files/python-demo.txt' : 'source/tokens/panel_test.py';
        const initial = Array.from({length: 180}, (_, index) => `# Line ${index + 1}: ${'retained content '.repeat(12)}`).join('\n');
        if (resource === 'files') {
            await page.evaluate(initial => {
                const lab = (window as any).__MAKEPROJECT_LAB__;
                const workspace = lab.getState().workspace;
                workspace.files['python-demo.txt'] = initial;
                lab.setWorkspace(workspace);
            }, initial);
            await page.getByRole('tree', {name: 'File templates', exact: true}).getByRole('treeitem', {name: 'python-demo.txt', exact: true}).click();
            await page.getByRole('textbox', {name: 'Search file templates', exact: true}).fill('python-demo');
        } else {
            await page.evaluate(initial => {
                const lab = (window as any).__MAKEPROJECT_LAB__;
                lab.updateTokens({...lab.getState().settings, custom_tokens: {
                    panel_test: {type: 'text', value: initial}, other_token: {type: 'text', value: 'Other'},
                }});
            }, initial);
            await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
            await page.getByRole('option', {name: 'panel_test', exact: true}).click();
            await page.getByRole('textbox', {name: 'Search tokens', exact: true}).fill('panel');
        }
        await settledEditor(page, key);
        await page.evaluate(key => {
            const editor = (window as any).__makeprojectEditors.get(key);
            (window as any).__resourcePanelEditor = editor;
            editor.pushUndoStop();
            editor.executeEdits('collapse-test', [{range: {startLineNumber: 55, startColumn: 1, endLineNumber: 55, endColumn: 1}, text: '# Edited: '}]);
            editor.pushUndoStop();
            editor.setPosition({lineNumber: 55, column: 7});
        }, key);
        // Monaco measures line widths on a render frame after a model change.
        // Wait for a real scroll range before asking it to restore an offset.
        await expect.poll(() => page.evaluate(key => {
            const editor = (window as any).__makeprojectEditors.get(key);
            return editor.getScrollWidth() - editor.getLayoutInfo().width;
        }, key)).toBeGreaterThan(100);
        await page.evaluate(key => {
            const editor = (window as any).__makeprojectEditors.get(key);
            editor.setScrollPosition({scrollTop: 800, scrollLeft: 100});
        }, key);
        await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getScrollLeft(), key)).toBeGreaterThan(0);
        const before = await page.evaluate(key => {
            const editor = (window as any).__makeprojectEditors.get(key);
            return {value: editor.getValue(), position: editor.getPosition(), top: editor.getScrollTop(), left: editor.getScrollLeft()};
        }, key);
        expect(before.top).toBeGreaterThan(0);
        expect(before.left).toBeGreaterThan(0);
        const expandedProjectHeight = (await page.getByTestId('yaml-editor').boundingBox())!.height;
        await minimize(page).click();
        await expect(content(page)).toBeHidden();
        await expect(content(page)).toHaveAttribute('inert', '');
        await expect(page.locator('.main-pane')).toHaveClass(/resources-collapsed/);
        await expect.poll(async () => (await page.getByTestId('yaml-editor').boundingBox())!.height).toBeGreaterThan(expandedProjectHeight + 100);
        await expect(page.getByRole('separator', {name: 'Project and file editors', exact: true})).toHaveCount(0);
        await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key)?.hasTextFocus(), projectKey)).toBe(true);
        await page.getByRole('tab', {name: resource === 'files' ? 'File templates' : 'Custom tokens', exact: true}).click();
        await expect(content(page)).toBeVisible();
        await settledEditor(page, key);
        const after = await page.evaluate(key => {
            const editor = (window as any).__makeprojectEditors.get(key);
            return {same: editor === (window as any).__resourcePanelEditor, value: editor.getValue(), position: editor.getPosition(), top: editor.getScrollTop(), left: editor.getScrollLeft()};
        }, key);
        expect(after.same).toBe(true);
        expect(after.value).toBe(before.value);
        expect(after.position).toEqual(before.position);
        expect(Math.abs(after.top - before.top)).toBeLessThanOrEqual(1);
        expect(Math.abs(after.left - before.left)).toBeLessThanOrEqual(1);
        await expect(page.getByRole('textbox', {name: resource === 'files' ? 'Search file templates' : 'Search tokens', exact: true}))
            .toHaveValue(resource === 'files' ? 'python-demo' : 'panel');
        await page.evaluate(key => {
            const editor = (window as any).__makeprojectEditors.get(key);
            editor.focus();
            (window as any).__MAKEPROJECT_LAB__.menuAction('undo');
        }, key);
        await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), key)).toBe(initial);
    });
}

test('resizing and collapsed state persist across reload without changing the remembered ratio', async ({page}) => {
    await ready(page);
    const handle = page.getByRole('separator', {name: 'Project and file editors', exact: true});
    const initialRatio = await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().layout.main);
    const box = (await handle.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2, box.y + 60, {steps: 5});
    await page.mouse.up();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().layout.main)).toBeGreaterThan(initialRatio);
    const ratio = await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().layout.main);
    const height = (await page.locator('.library-pane').boundingBox())!.height;
    await minimize(page).click();
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(expand(page)).toBeVisible();
    await expect(content(page)).toBeHidden();
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().layout.main)).toBe(ratio);
    await page.getByRole('tab', {name: 'File templates', exact: true}).click();
    await expect(content(page)).toBeVisible();
    expect((await page.locator('.library-pane').boundingBox())!.height).toBeCloseTo(height, 0);
    await handle.focus();
    await page.keyboard.press('ArrowUp');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().layout.main)).toBeCloseTo(ratio - 2, 4);
    await minimize(page).click();
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('reset-layout'));
    await expect(content(page)).toBeVisible();
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().layout.main)).toBe(initialRatio);
});

test('keyboard and menu toggles preserve focus and avoid hidden editors or open dialogs', async ({page}) => {
    await ready(page);
    const values = await page.evaluate(projectKey => {
        const editor = (window as any).__makeprojectEditors.get(projectKey);
        const project = editor.getValue();
        editor.pushUndoStop();
        editor.executeEdits('collapse-focus-test', [{range: {startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: 1}, text: '# Temporary edit\n'}]);
        editor.pushUndoStop();
        const file = (window as any).__makeprojectEditors.get('source/files/typst/presentation.typ');
        file.focus();
        return {project, file: file.getValue()};
    }, projectKey);
    await page.keyboard.press('Meta+j');
    await expect(content(page)).toBeHidden();
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key)?.hasTextFocus(), projectKey)).toBe(true);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('undo'));
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), projectKey)).toBe(values.project);
    expect(await page.evaluate(() => (window as any).__makeprojectEditors.get('source/files/typst/presentation.typ').getValue())).toBe(values.file);
    await expand(page).focus();
    for (let count = 0; count < 8; count++) {
        await page.keyboard.press('Tab');
        expect(await page.evaluate(() => !!document.activeElement?.closest('#resource-content'))).toBe(false);
    }
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('toggle-resources'));
    await expect(content(page)).toBeVisible();
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await page.keyboard.press('Meta+j');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('toggle-resources'));
    await expect(page.getByRole('dialog', {name: 'Settings', exact: true})).toBeVisible();
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().resourcesCollapsed)).toBe(false);
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await minimize(page).click();
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await expect(content(page)).toBeVisible();
    await expect(page.getByRole('tab', {name: 'Custom tokens', exact: true})).toHaveAttribute('aria-selected', 'true');
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await expect(content(page)).toBeVisible();
});

test('the same file error repeatedly reopens and focuses its exact source line', async ({page}) => {
    await ready(page);
    await page.evaluate(() => {
        const lab = (window as any).__MAKEPROJECT_LAB__;
        const workspace = lab.getState().workspace;
        workspace.files['typst/presentation.typ'] = workspace.files['typst/presentation.typ'].replace('2 + 3', "context['missing_panel_key']");
        lab.setWorkspace(workspace);
    });
    await expect(page.locator('.error-link')).toContainText('missing_panel_key');
    const line = await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getResult().error.template_line);
    expect(line).toBeGreaterThan(1);
    for (let attempt = 0; attempt < 2; attempt++) {
        await minimize(page).click();
        await expect(content(page)).toBeHidden();
        await page.locator('.error-link').click();
        await expect(content(page)).toBeVisible();
        await expect(page.getByRole('tab', {name: 'File templates', exact: true})).toHaveAttribute('aria-selected', 'true');
        await expect.poll(() => page.evaluate(() => {
            const editor = (window as any).__makeprojectEditors.get('source/files/typst/presentation.typ');
            return {line: editor?.getPosition()?.lineNumber, focused: editor?.hasTextFocus()};
        })).toEqual({line, focused: true});
        await page.evaluate(() => (window as any).__makeprojectEditors.get('source/files/typst/presentation.typ').setPosition({lineNumber: 1, column: 1}));
    }
});

test('the compact bar fits a narrow workspace and reopened editor lines render in both themes', async ({page}) => {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.setViewportSize({width: 1024, height: 768});
    await ready(page);
    for (const appearance of ['dark', 'light'] as const) {
        await page.emulateMedia({colorScheme: appearance});
        await expect(page.locator('html')).toHaveAttribute('data-theme', appearance);
        await minimize(page).click();
        await expect(content(page)).toBeHidden();
        const geometry = await page.locator('.library-pane').evaluate(panel => {
            const rect = panel.getBoundingClientRect();
            const controls = [...panel.querySelectorAll<HTMLElement>('[role="tab"], [aria-expanded]')]
                .filter(element => element.getClientRects().length).map(element => element.getBoundingClientRect());
            return {height: rect.height, outside: controls.some(control => control.left < rect.left || control.right > rect.right + 1), overflow: document.documentElement.scrollWidth - innerWidth};
        });
        expect(geometry.height).toBeGreaterThanOrEqual(42);
        expect(geometry.height).toBeLessThanOrEqual(44);
        expect(geometry.outside).toBe(false);
        expect(geometry.overflow).toBeLessThanOrEqual(1);
        await settledEditor(page, projectKey);
        await page.screenshot({path: test.info().outputPath(`resource-panel-collapsed-${appearance}.png`)});
        await expand(page).click();
        await settledEditor(page, 'source/files/typst/presentation.typ');
        await expect.poll(() => page.getByTestId('file-editor').evaluate(host => {
            const lines = [...host.querySelectorAll<HTMLElement>('.view-lines > .view-line')].slice(0, 2).map(line => line.getBoundingClientRect());
            return lines.length === 2 && lines.every(line => line.height > 0) && lines[1].top >= lines[0].bottom - 1;
        })).toBe(true);
        await page.screenshot({path: test.info().outputPath(`resource-panel-${appearance}.png`)});
    }
    expect(errors).toEqual([]);
});
