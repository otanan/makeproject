import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';

const keyFor = (name: string) => `source/tokens/${encodeURIComponent(name)}.py`;
const list = (page: Page) => page.getByRole('listbox', {name: 'Custom tokens', exact: true});
const row = (page: Page, name: string) => list(page).getByRole('option', {name, exact: true});

async function populate(page: Page, count = 3) {
    await page.evaluate(count => {
        const app = (window as any).__MAKEPROJECT_LAB__;
        const tokens = Object.fromEntries(Array.from({length: count}, (_, i) => [`token_${String(i).padStart(3, '0')}`, {type: i % 2 ? 'text' : 'python', value: `value = ${i}`} ]));
        app.updateTokens({...app.getState().settings, custom_tokens: tokens});
    }, count);
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await expect(list(page).getByRole('option')).toHaveCount(count);
}

async function activeValue(page: Page, name: string) {
    return page.evaluate(key => (window as any).__makeprojectEditors.get(key)?.getModel()?.getValue() ?? null, keyFor(name));
}

async function expectActive(page: Page, name: string) {
    await expect(row(page, name)).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('combobox', {name: `Type for token ${name}`, exact: true})).toBeVisible();
    await expect.poll(() => activeValue(page, name)).not.toBe(null);
}

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
});

test('arrow and Home/End navigation activate the token immediately and Enter enters its editor', async ({page}) => {
    await populate(page, 100);
    await row(page, 'token_000').click();
    await page.keyboard.press('ArrowDown');
    await expectActive(page, 'token_001');
    await expect(row(page, 'token_001')).toBeFocused();
    await expect.poll(() => activeValue(page, 'token_001')).toBe('value = 1');
    await page.keyboard.press('End');
    await expectActive(page, 'token_099');
    await expect(row(page, 'token_099')).toBeInViewport();
    await page.keyboard.press('ArrowUp');
    await expectActive(page, 'token_098');
    await page.keyboard.press('Home');
    await expectActive(page, 'token_000');
    await expect(row(page, 'token_000')).toBeFocused();
    await page.keyboard.press('Enter');
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key)?.hasTextFocus(), keyFor('token_000'))).toBe(true);
});

test('search preserves the active editor, arrow navigation searches results, and clearing reveals the active row', async ({page}) => {
    await populate(page, 100);
    await row(page, 'token_099').click();
    const search = page.getByRole('textbox', {name: 'Search tokens', exact: true});
    await search.fill('token_00');
    await expect(list(page).getByRole('option')).toHaveCount(10);
    await expect.poll(() => activeValue(page, 'token_099')).toBe('value = 99');
    await search.press('ArrowDown');
    await expectActive(page, 'token_000');
    await expect(row(page, 'token_000')).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expectActive(page, 'token_001');
    await search.fill('no_matching_token');
    await expect(list(page).getByRole('option')).toHaveCount(0);
    await expect(list(page)).toContainText(/No matching tokens/);
    await expect.poll(() => activeValue(page, 'token_001')).toBe('value = 1');
    await page.getByRole('button', {name: 'Clear search', exact: true}).click();
    await expect(list(page).getByRole('option')).toHaveCount(100);
    await expect(row(page, 'token_001')).toBeInViewport();
    await expectActive(page, 'token_001');
});

test('token switches and resource tabs retain draft text, selection, search and Monaco undo', async ({page}) => {
    await populate(page);
    await row(page, 'token_000').click();
    await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.setPosition({lineNumber: 1, column: editor.getModel().getLineMaxColumn(1)});
        editor.focus();
    }, keyFor('token_000'));
    await page.keyboard.press('Meta+/');
    await expect.poll(() => activeValue(page, 'token_000')).toBe('# value = 0');
    await row(page, 'token_002').click();
    await row(page, 'token_000').click();
    await expect.poll(() => activeValue(page, 'token_000')).toBe('# value = 0');
    const search = page.getByRole('textbox', {name: 'Search tokens', exact: true});
    await search.fill('token_000');
    await page.getByRole('tab', {name: 'File templates', exact: true}).click();
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await expect(search).toHaveValue('token_000');
    await expectActive(page, 'token_000');
    await expect.poll(() => activeValue(page, 'token_000')).toBe('# value = 0');
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).focus(), keyFor('token_000'));
    await page.keyboard.press('Meta+z');
    await expect.poll(() => activeValue(page, 'token_000')).toBe('value = 0');
    await page.keyboard.press('Meta+Shift+z');
    await expect.poll(() => activeValue(page, 'token_000')).toBe('# value = 0');
});

test('active text token stays attached and editable through library undo and redo', async ({page}) => {
    await populate(page);
    await row(page, 'token_001').click();
    await page.evaluate(() => {
        const app = (window as any).__MAKEPROJECT_LAB__;
        const settings = app.getState().settings;
        app.updateTokens({...settings, custom_tokens: {...settings.custom_tokens, token_001: {type: 'text', value: 'Changed text'}}});
    });
    await expect.poll(() => activeValue(page, 'token_001')).toBe('Changed text');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(true));
    await expect.poll(() => activeValue(page, 'token_001')).toBe('value = 1');
    await expectActive(page, 'token_001');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.historyAction(false));
    await expect.poll(() => activeValue(page, 'token_001')).toBe('Changed text');
    await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.setPosition({lineNumber: 1, column: editor.getModel().getLineMaxColumn(1)});
        editor.focus();
    }, keyFor('token_001'));
    await page.keyboard.type(' is editable');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens.token_001.value)).toBe('Changed text is editable');
});

test('an empty collection creates a focused token, validates names, and confirms deletion', async ({page}) => {
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await expect(list(page).getByRole('option')).toHaveCount(0);
    await page.getByRole('button', {name: 'New token', exact: true}).first().click();
    const name = page.getByRole('textbox', {name: 'Token name', exact: true});
    await expect(name).toBeFocused();
    await name.fill('not a token');
    await page.getByRole('dialog').getByRole('button', {name: 'Create token', exact: true}).click();
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText('letters, numbers and underscores');
    await name.fill('contact');
    await page.getByRole('dialog').getByRole('button', {name: 'Create token', exact: true}).click();
    await expectActive(page, 'contact');
    await expect(page.locator('.token-footer')).toContainText('{mp:contact}');
    await row(page, 'contact').click({button: 'right'});
    await page.getByRole('menuitem', {name: /^Delete/}).click();
    await expect(page.getByRole('dialog', {name: 'Delete token', exact: true})).toBeVisible();
    await page.getByRole('dialog').getByRole('button', {name: 'Cancel', exact: true}).click();
    await expectActive(page, 'contact');
    await page.getByRole('button', {name: 'Token actions', exact: true}).click();
    await page.getByRole('menuitem', {name: /^Delete/}).click();
    await page.getByRole('dialog').getByRole('button', {name: 'Delete', exact: true}).click();
    await expect(list(page).getByRole('option')).toHaveCount(0);
    await expect(page.locator('.token-detail .monaco-editor')).toHaveCount(0);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens)).toEqual({});
});

test('copy reference and token actions work by keyboard, including focus recovery for a filtered-out active token', async ({page, context}) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await populate(page);
    await row(page, 'token_000').focus();
    await page.keyboard.press('F2');
    const name = page.getByRole('textbox', {name: 'Token name', exact: true});
    await expect(page.getByRole('dialog', {name: 'Rename token', exact: true})).toBeVisible();
    await expect(name).toBeFocused();
    await expect(name).toHaveValue('token_000');
    await page.keyboard.press('Escape');
    await expect(row(page, 'token_000')).toBeFocused();
    await page.keyboard.press('Shift+F10');
    await expect(page.getByRole('menuitem', {name: /^Rename/})).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expect(page.getByRole('menuitem', {name: /^Duplicate/})).toBeFocused();
    await page.keyboard.press('End');
    await expect(page.getByRole('menuitem', {name: /^Delete/})).toBeFocused();
    await page.keyboard.press('Home');
    await expect(page.getByRole('menuitem', {name: /^Rename/})).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menu')).toHaveCount(0);
    await expect(row(page, 'token_000')).toBeFocused();
    await page.getByRole('button', {name: 'Copy reference', exact: true}).focus();
    await page.keyboard.press('Enter');
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('{mp:token_000}');
    const search = page.getByRole('textbox', {name: 'Search tokens', exact: true});
    await search.fill('token_001');
    await expect(row(page, 'token_000')).toHaveCount(0);
    await page.getByRole('button', {name: 'Token actions', exact: true}).focus();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('menuitem', {name: /^Rename/})).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expect(page.getByRole('menuitem', {name: /^Duplicate/})).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menu')).toHaveCount(0);
    await expect(search).toBeFocused();
    await expect.poll(() => activeValue(page, 'token_000')).toBe('value = 0');
});
