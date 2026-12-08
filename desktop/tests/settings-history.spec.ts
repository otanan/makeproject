import {expect, test, type Page} from '@playwright/test';
import {settingsSection} from './settingsFixture';
import {resetLibrary} from './libraryFixture';

test.beforeEach(async ({request}) => {await resetLibrary(request);});

async function ready(page: Page) {
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(page.getByRole('button', {name: 'Settings', exact: true})).toBeEnabled();
}

test('interface and destination preferences survive reopening without marking templates dirty', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    const dialog = page.getByRole('dialog', {name: 'Settings', exact: true});
    await expect(dialog.getByRole('tab', {name: 'Appearance', exact: true})).toHaveAttribute('aria-selected', 'true');
    await page.getByRole('button', {name: 'Increase interface text size', exact: true}).click();
    await expect(page.getByRole('slider', {name: 'Interface text size', exact: true})).toHaveValue('13');
    await expect(page.locator('body')).toHaveCSS('font-size', '13px');
    await page.getByRole('button', {name: 'Increase editor text size', exact: true}).click();
    await expect(page.getByRole('slider', {name: 'Editor text size', exact: true})).toHaveValue('13');
    await settingsSection(page, 'Generation');
    await page.getByRole('textbox', {name: 'Default destination folder', exact: true}).fill('/private/tmp');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
    await page.getByRole('button', {name: 'Done', exact: true}).click();
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(page.locator('body')).toHaveCSS('font-size', '13px');
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await expect(page.getByRole('slider', {name: 'Interface text size', exact: true})).toHaveValue('13');
    await expect(page.getByRole('slider', {name: 'Editor text size', exact: true})).toHaveValue('13');
    await settingsSection(page, 'Generation');
    await expect(page.getByRole('textbox', {name: 'Default destination folder', exact: true})).toHaveValue('/private/tmp');
    await page.getByRole('button', {name: 'Done', exact: true}).click();
    await page.getByRole('button', {name: 'Generate project…', exact: true}).click();
    await expect(page.getByRole('textbox', {name: 'Destination folder', exact: true})).toHaveValue('/private/tmp');
});

test('font size buttons step by one, work from the keyboard and respect both slider bounds', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    for (const kind of ['interface', 'editor']) {
        const label = `${kind[0].toUpperCase()}${kind.slice(1)} text size`;
        const slider = page.getByRole('slider', {name: label, exact: true});
        const decrease = page.getByRole('button', {name: `Decrease ${kind} text size`, exact: true});
        const increase = page.getByRole('button', {name: `Increase ${kind} text size`, exact: true});
        await slider.focus();
        await page.keyboard.press('Home');
        await expect(slider).toHaveValue('8');
        await expect(decrease).toBeDisabled();
        await increase.focus();
        await page.keyboard.press('Enter');
        await expect(slider).toHaveValue('9');
        await expect(decrease).toBeEnabled();
        await slider.focus();
        await page.keyboard.press('End');
        await expect(slider).toHaveValue('36');
        await expect(increase).toBeDisabled();
        await decrease.focus();
        await page.keyboard.press('Space');
        await expect(slider).toHaveValue('35');
        await expect(increase).toBeEnabled();
        // Restore ordinary interface sizing before checking the next slider.
        await slider.focus();
        await page.keyboard.press('Home');
        for (let step = 0; step < 4; step++) await page.keyboard.press('ArrowRight');
    }
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
});

test('settings sections activate immediately with arrow keys and expose only the selected controls', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    const dialog = page.getByRole('dialog', {name: 'Settings', exact: true});
    const tabs = dialog.getByRole('tablist', {name: 'Settings sections', exact: true});
    await expect(tabs.getByRole('tab')).toHaveCount(4);
    await tabs.getByRole('tab', {name: 'Appearance', exact: true}).focus();
    for (const name of ['Generation', 'Python', 'Library']) {
        await page.keyboard.press('ArrowDown');
        await expect(tabs.getByRole('tab', {name, exact: true})).toBeFocused();
        await expect(tabs.getByRole('tab', {name, exact: true})).toHaveAttribute('aria-selected', 'true');
        await expect(dialog.getByRole('tabpanel', {name, exact: true})).toBeVisible();
        await expect(dialog.getByRole('tabpanel')).toHaveCount(1);
    }
    await page.keyboard.press('Home');
    await expect(tabs.getByRole('tab', {name: 'Appearance', exact: true})).toBeFocused();
    await expect(page.getByRole('slider', {name: 'Interface text size', exact: true})).toBeVisible();
    await expect(page.getByRole('textbox', {name: 'Python interpreter', exact: true})).toHaveCount(0);
    await page.keyboard.press('End');
    await expect(tabs.getByRole('tab', {name: 'Library', exact: true})).toBeFocused();
    await page.keyboard.press('ArrowUp');
    await expect(tabs.getByRole('tab', {name: 'Python', exact: true})).toBeFocused();
    await expect(page.getByRole('textbox', {name: 'Python interpreter', exact: true})).toBeVisible();
});

test('settings resize with a pointer and keyboard and remember their dimensions after reopening', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    const dialog = page.getByRole('dialog', {name: 'Settings', exact: true});
    const corner = dialog.getByRole('button', {name: 'Resize Settings', exact: true});
    const before = (await dialog.boundingBox())!;
    const handle = (await corner.boundingBox())!;
    await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
    await page.mouse.down();
    await page.mouse.move(handle.x + handle.width / 2 + 90, handle.y + handle.height / 2 + 55, {steps: 8});
    await page.mouse.up();
    await expect.poll(async () => (await dialog.boundingBox())!.width).toBeGreaterThan(before.width + 40);
    await expect.poll(async () => (await dialog.boundingBox())!.height).toBeGreaterThan(before.height + 30);
    const dragged = (await dialog.boundingBox())!;
    await corner.focus();
    await page.keyboard.press('Shift+ArrowLeft');
    await page.keyboard.press('Shift+ArrowUp');
    await expect.poll(async () => Math.round((await dialog.boundingBox())!.width)).toBe(Math.round(dragged.width) - 1);
    await expect.poll(async () => Math.round((await dialog.boundingBox())!.height)).toBe(Math.round(dragged.height) - 1);
    const resized = (await dialog.boundingBox())!;
    await expect(dialog.getByRole('button', {name: 'Done', exact: true})).toBeInViewport();
    await page.getByRole('button', {name: 'Done', exact: true}).click();
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    expect((await dialog.boundingBox())!.width).toBeCloseTo(resized.width, 0);
    expect((await dialog.boundingBox())!.height).toBeCloseTo(resized.height, 0);
    await page.getByRole('button', {name: 'Done', exact: true}).click();
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    expect((await dialog.boundingBox())!.width).toBeCloseTo(resized.width, 0);
    expect((await dialog.boundingBox())!.height).toBeCloseTo(resized.height, 0);
});

test('resizing against the window edges keeps the opposite corner anchored', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    const dialog = page.getByRole('dialog', {name: 'Settings', exact: true});
    const original = (await dialog.boundingBox())!;
    const handle = (await dialog.getByRole('button', {name: 'Resize Settings', exact: true}).boundingBox())!;
    const point = {x: handle.x + handle.width / 2, y: handle.y + handle.height / 2};
    await page.mouse.move(point.x, point.y);
    await page.mouse.down();
    await page.mouse.move(page.viewportSize()!.width - 1, page.viewportSize()!.height - 1, {steps: 8});
    let resized = (await dialog.boundingBox())!;
    expect(resized.x).toBeCloseTo(original.x, 0);
    expect(resized.y).toBeCloseTo(original.y, 0);
    expect(resized.x + resized.width).toBeLessThanOrEqual(page.viewportSize()!.width);
    expect(resized.y + resized.height).toBeLessThanOrEqual(page.viewportSize()!.height);
    await page.mouse.move(point.x + 30, point.y + 30, {steps: 8});
    await page.mouse.up();
    resized = (await dialog.boundingBox())!;
    expect(resized.x).toBeCloseTo(original.x, 0);
    expect(resized.y).toBeCloseTo(original.y, 0);
    expect(resized.width).toBeGreaterThan(original.width);
    expect(resized.height).toBeGreaterThan(original.height);
});

test('small windows and maximum interface text keep settings sections and actions reachable', async ({page}) => {
    await page.setViewportSize({width: 900, height: 650});
    await ready(page);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    const dialog = page.getByRole('dialog', {name: 'Settings', exact: true});
    await page.getByRole('slider', {name: 'Interface text size', exact: true}).focus();
    await page.keyboard.press('End');
    await expect(page.locator('body')).toHaveCSS('font-size', '36px');
    for (const name of ['Appearance', 'Generation', 'Python', 'Library'] as const) {
        await settingsSection(page, name);
        const panel = dialog.getByRole('tabpanel', {name, exact: true});
        await expect(panel).toBeVisible();
        const size = await dialog.boundingBox();
        expect(size!.x).toBeGreaterThanOrEqual(0);
        expect(size!.y).toBeGreaterThanOrEqual(0);
        expect(size!.x + size!.width).toBeLessThanOrEqual(901);
        expect(size!.y + size!.height).toBeLessThanOrEqual(651);
        await expect(dialog.getByRole('button', {name: 'Done', exact: true})).toBeInViewport();
        expect(await panel.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
    }
    await page.getByRole('button', {name: 'Import a copy…', exact: true}).scrollIntoViewIfNeeded();
    await expect(page.getByRole('button', {name: 'Import a copy…', exact: true})).toBeInViewport();
    await expect(dialog.getByRole('button', {name: 'Done', exact: true})).toBeInViewport();
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
});

test('Python settings retain explicit save semantics inside the revised settings panel', async ({page, request}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Python');
    await page.evaluate(value => (window as any).__makeprojectEditors.get('source/settings/preamble.py').setValue(value), 'release_test_value = 42');
    await settingsSection(page, 'Appearance');
    await page.getByRole('button', {name: 'Increase editor text size', exact: true}).click();
    await settingsSection(page, 'Python');
    expect(await page.evaluate(() => (window as any).__makeprojectEditors.get('source/settings/preamble.py').getValue())).toBe('release_test_value = 42');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    const readLibrary = async () => {
        const health = await request.get('/api/health');
        const response = await request.post('/api/library', {
            headers: {Origin: new URL(health.url()).origin},
            data: {version: 1, action: 'load'},
        });
        const result = await response.json();
        expect(result.ok, result.error?.message).toBe(true);
        return result.data;
    };
    expect((await readLibrary()).settings.python_preamble).toBe('');
    await page.getByRole('button', {name: 'Save changes', exact: true}).click();
    await expect.poll(async () => (await readLibrary()).settings.python_preamble).toBe('release_test_value = 42');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
});

test('native menu commands cannot edit or focus the hidden Python preamble', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Python');
    await page.evaluate(() => {
        const editor = (window as any).__makeprojectEditors.get('source/settings/preamble.py');
        editor.setValue('helper = 4');
        editor.setPosition({lineNumber: 1, column: 11});
        editor.focus();
    });
    await page.keyboard.type('2');
    const preamble = () => page.evaluate(() => (window as any).__makeprojectEditors.get('source/settings/preamble.py').getValue());
    await expect.poll(preamble).toBe('helper = 42');
    await settingsSection(page, 'Appearance');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('undo'));
    expect(await preamble()).toBe('helper = 42');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('find'));
    expect(await page.evaluate(() => !!document.activeElement?.closest('[hidden]'))).toBe(false);
    await expect(page.getByRole('tab', {name: 'Appearance', exact: true})).toBeFocused();
    await settingsSection(page, 'Python');
    await expect(page.getByTestId('python-preamble-editor').locator('.find-widget.visible')).toHaveCount(0);
    await page.evaluate(() => {
        (window as any).__makeprojectEditors.get('source/settings/preamble.py').focus();
        (window as any).__MAKEPROJECT_LAB__.menuAction('undo');
    });
    await expect.poll(preamble).toBe('helper = 4');
});

test('release history shows dated releases together in a scrollable timeline', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Help', exact: true}).click();
    await page.getByRole('button', {name: /^What.s new$/}).click();
    const dialog = page.getByRole('dialog', {name: /^What.s new$/});
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText('Installed 3.0.0', {exact: true})).toBeVisible();
    await expect(dialog.locator('time[datetime="2026-12-02"]')).toHaveCount(1);
    await expect(dialog.getByRole('combobox')).toHaveCount(0);
    await expect(dialog.locator('.release-entry')).toHaveCount(14);
    expect(await dialog.locator('.release-version').allTextContents()).toEqual(['3.0.0', '2.7.7', '2.7.6', '2.7.5', '2.7.4', '2.7.3', '2.7.2', '2.7.1', '2.7.0', '2.6.1', '2.6.0', '2.5.0', '2.4.1', '2.4.0']);
    const timeline = dialog.locator('.release-timeline');
    await expect.poll(() => timeline.evaluate(element => element.scrollHeight > element.clientHeight)).toBe(true);
    await dialog.getByRole('article', {name: 'Version 2.4.0', exact: true}).scrollIntoViewIfNeeded();
    await expect(dialog.getByRole('heading', {name: 'MakeProject 2.4.0', exact: true})).toBeInViewport();
    await expect(dialog.getByText('Release notes are available offline.', {exact: false})).toBeVisible();
    await expect(dialog.getByRole('button', {name: 'Done', exact: true})).toBeInViewport();
    const search = dialog.getByRole('searchbox', {name: 'Search release notes'});
    await search.fill('autocomplete');
    expect(await dialog.locator('.release-entry').count()).toBeGreaterThan(1);
    await search.fill('2.7.3');
    await expect(dialog.locator('.release-entry')).toHaveCount(1);
    await expect(dialog.getByRole('article', {name: 'Version 2.7.3', exact: true})).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(dialog).toBeVisible();
    await expect(search).toHaveValue('');
    await dialog.getByRole('navigation', {name: 'Jump to release date'}).getByRole('button', {name: 'November 29, 2026'}).click();
    await expect(dialog.getByRole('heading', {name: 'MakeProject 2.4.0', exact: true})).toBeInViewport();
});
