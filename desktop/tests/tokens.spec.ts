import {expect, test, type Page} from '@playwright/test';
import {settingsSection} from './settingsFixture';
import {resetLibrary} from './libraryFixture';

const keyFor = (name: string) => `source/tokens/${encodeURIComponent(name)}.py`;
const preambleKey = 'source/settings/preamble.py';

async function editorInfo(page: Page, key: string) {
    return page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        const model = editor?.getModel();
        return model ? {value: model.getValue(), language: model.getLanguageId(), uri: model.uri.toString()} : null;
    }, key);
}

async function edit(page: Page, key: string, value: string) {
    await expect.poll(() => editorInfo(page, key)).not.toBe(null);
    await page.evaluate(({key, value}) => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.setValue(value);
        editor.setPosition({lineNumber: 1, column: 1});
        editor.focus();
    }, {key, value});
}

async function selectToken(page: Page, name: string) {
    await page.getByRole('listbox', {name: 'Custom tokens', exact: true}).getByRole('option', {name, exact: true}).click();
    await expect.poll(() => editorInfo(page, keyFor(name))).not.toBe(null);
}

async function tokenAction(page: Page, name: string, action: 'Rename' | 'Duplicate' | 'Delete') {
    await selectToken(page, name);
    await page.getByRole('button', {name: 'Token actions', exact: true}).click();
    await page.getByRole('menuitem', {name: new RegExp(`^${action}`)}).click();
    if (action === 'Delete') {
        await page.getByRole('dialog', {name: 'Delete token', exact: true}).getByRole('button', {name: 'Delete', exact: true}).click();
        await expect(page.getByRole('dialog')).toHaveCount(0);
    }
}

async function add(page: Page, name: string, type: 'text' | 'python' = 'text', value = '') {
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await page.getByRole('button', {name: 'New token', exact: true}).first().click();
    const input = page.getByRole('textbox', {name: 'Token name', exact: true});
    await expect(input).toBeFocused();
    await input.fill(name);
    await page.getByRole('dialog').getByRole('button', {name: 'Create token', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.getByRole('option', {name, exact: true})).toHaveAttribute('aria-selected', 'true');
    if (type === 'python') await page.getByRole('combobox', {name: `Type for token ${name}`, exact: true}).selectOption('python');
    await edit(page, keyFor(name), value);
}

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
});

test('Python token values use Monaco highlighting and editor comment, undo and redo commands', async ({page}) => {
    await add(page, 'answer', 'python', 'value = 40\nvalue + 2');
    expect((await editorInfo(page, keyFor('answer')))?.language).toBe('python');
    await expect(page.locator('[data-testid="token-editor-answer"] .monaco-editor')).toBeVisible();
    await page.keyboard.press('Meta+/');
    await expect.poll(async () => (await editorInfo(page, keyFor('answer')))?.value).toBe('# value = 40\nvalue + 2');
    await page.keyboard.press('Meta+z');
    await expect.poll(async () => (await editorInfo(page, keyFor('answer')))?.value).toBe('value = 40\nvalue + 2');
    await page.keyboard.press('Meta+Shift+z');
    await expect.poll(async () => (await editorInfo(page, keyFor('answer')))?.value).toBe('# value = 40\nvalue + 2');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens.answer.value)).toBe('# value = 40\nvalue + 2');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
});

test('closing a naming dialog restores focus without a later frame stealing it from the editor', async ({page}) => {
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await page.getByRole('button', {name: 'New token', exact: true}).first().click();
    await page.getByRole('textbox', {name: 'Token name', exact: true}).fill('answer');
    const releaseFrames = await page.evaluateHandle(() => {
        const requestFrame = window.requestAnimationFrame;
        let holding = true;
        const callbacks: Array<[FrameRequestCallback, number]> = [];
        // Hold callbacks, not React commits, so the test reproduces a delayed
        // frame deterministically instead of relying on machine speed.
        window.requestAnimationFrame = callback => requestFrame(time => {
            if (holding) callbacks.push([callback, time]);
            else callback(time);
        });
        return async () => {
            holding = false;
            window.requestAnimationFrame = requestFrame;
            for (const [callback, time] of callbacks.splice(0)) callback(time);
            await new Promise<void>(resolve => requestFrame(() => resolve()));
        };
    });
    try {
        // Click directly while animation callbacks are held; Playwright's
        // pointer-action stability checks themselves use animation frames.
        await page.getByRole('dialog').getByRole('button', {name: 'Create token', exact: true}).evaluate((button: HTMLButtonElement) => button.click());
        await expect(page.getByRole('dialog')).toHaveCount(0);
        await expect(page.getByRole('option', {name: 'answer', exact: true})).toBeFocused();
        await edit(page, keyFor('answer'), '40 + 2');
        await releaseFrames.evaluate(release => release());
        expect(await page.evaluate(key => (window as any).__makeprojectEditors.get(key).hasTextFocus(), keyFor('answer'))).toBe(true);
        await page.keyboard.type('answer = ');
        await expect.poll(async () => (await editorInfo(page, keyFor('answer')))?.value).toBe('answer = 40 + 2');
    } finally {
        await releaseFrames.evaluate(release => release());
        await releaseFrames.dispose();
    }
});

test('renaming focuses the name, rejects collisions and retains the current Python draft without rewriting template references', async ({page}) => {
    await edit(page, 'source/files/typst/presentation.typ', 'Existing reference: {mp:answer}\n');
    await add(page, 'answer', 'python', '40 + 2');
    await add(page, 'occupied', 'text', 'Keep this value');
    await selectToken(page, 'answer');
    const previous = await editorInfo(page, keyFor('answer'));
    await tokenAction(page, 'answer', 'Rename');
    const name = page.getByRole('textbox', {name: 'Token name', exact: true});
    await expect(name).toBeFocused();
    expect(await name.evaluate((input: HTMLInputElement) => input.value.slice(input.selectionStart!, input.selectionEnd!))).toBe('answer');
    await name.fill('occupied');
    await page.getByRole('dialog').getByRole('button', {name: 'Rename', exact: true}).click();
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText('already exists');
    await name.fill('result');
    await page.getByRole('dialog').getByRole('button', {name: 'Rename', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect.poll(() => editorInfo(page, keyFor('result'))).toMatchObject({value: '40 + 2', language: 'python'});
    expect((await editorInfo(page, keyFor('result')))?.uri).not.toBe(previous?.uri);
    const state = await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState());
    expect(state.settings.custom_tokens.answer).toBeUndefined();
    expect(state.settings.custom_tokens.result).toEqual({type: 'python', value: '40 + 2'});
    expect(state.settings.custom_tokens.occupied).toEqual({type: 'text', value: 'Keep this value'});
    expect(state.workspace.files['typst/presentation.typ']).toBe('Existing reference: {mp:answer}\n');
});

test('duplicate asks for a name, copies the current draft independently, and saves through the library workflow', async ({page}) => {
    await add(page, 'answer', 'python', '21 * 2');
    await tokenAction(page, 'answer', 'Duplicate');
    const name = page.getByRole('textbox', {name: 'Token name', exact: true});
    await expect(name).toBeFocused();
    await expect(name).toHaveValue('answer_copy');
    expect(await name.evaluate((input: HTMLInputElement) => input.selectionEnd! - input.selectionStart!)).toBe('answer_copy'.length);
    await page.getByRole('dialog').getByRole('button', {name: 'Cancel', exact: true}).click();
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens.answer_copy)).toBeUndefined();
    await tokenAction(page, 'answer', 'Duplicate');
    await name.fill('another_answer');
    await page.getByRole('dialog').getByRole('button', {name: 'Duplicate', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect.poll(() => editorInfo(page, keyFor('another_answer'))).toMatchObject({value: '21 * 2', language: 'python'});
    await edit(page, keyFor('another_answer'), '7 * 6');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens.answer.value)).toBe('21 * 2');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.save());
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await selectToken(page, 'another_answer');
    await expect.poll(() => editorInfo(page, keyFor('another_answer'))).toMatchObject({value: '7 * 6', language: 'python'});
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens.answer)).toEqual({type: 'python', value: '21 * 2'});
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
});

test('switching token types and reusing a deleted name cannot revive old Python undo history', async ({page}) => {
    await add(page, 'answer', 'python', 'Old Python value');
    const first = await editorInfo(page, keyFor('answer'));
    await page.getByRole('combobox', {name: 'Type for token answer', exact: true}).selectOption('text');
    await expect.poll(() => editorInfo(page, keyFor('answer'))).toMatchObject({language: 'plaintext'});
    await edit(page, keyFor('answer'), 'New text value');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().settings.custom_tokens.answer)).toEqual({type: 'text', value: 'New text value'});
    await page.getByRole('combobox', {name: 'Type for token answer', exact: true}).selectOption('python');
    await expect.poll(() => editorInfo(page, keyFor('answer'))).toMatchObject({value: 'New text value'});
    expect((await editorInfo(page, keyFor('answer')))?.uri).not.toBe(first?.uri);
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).trigger('token-test', 'undo', null), keyFor('answer'));
    expect((await editorInfo(page, keyFor('answer')))?.value).toBe('New text value');
    await tokenAction(page, 'answer', 'Delete');
    await add(page, 'answer', 'python');
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).trigger('token-test', 'undo', null), keyFor('answer'));
    expect((await editorInfo(page, keyFor('answer')))?.value).toBe('');
    expect((await editorInfo(page, keyFor('answer')))?.uri).not.toBe(first?.uri);
});

test('the preamble grows with Settings and retains undo across reopening', async ({page}) => {
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Python');
    const host = page.getByTestId('python-preamble-editor');
    await host.scrollIntoViewIfNeeded();
    const height = (await host.boundingBox())!.height;
    await page.getByRole('button', {name: 'Resize Settings height', exact: true}).focus();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowDown');
    await expect.poll(async () => (await host.boundingBox())!.height).toBeGreaterThan(height + 20);
    await edit(page, preambleKey, 'shared = 40\nshared + 2');
    expect((await editorInfo(page, preambleKey))?.language).toBe('python');
    await page.keyboard.press('Meta+/');
    await expect.poll(async () => (await editorInfo(page, preambleKey))?.value).toBe('# shared = 40\nshared + 2');
    await page.getByRole('button', {name: 'Done', exact: true}).click();
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Python');
    await host.scrollIntoViewIfNeeded();
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).focus(), preambleKey);
    await page.keyboard.press('Meta+z');
    await expect.poll(async () => (await editorInfo(page, preambleKey))?.value).toBe('shared = 40\nshared + 2');
    await page.getByRole('button', {name: 'Save changes', exact: true}).click();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
    await page.getByRole('button', {name: 'Done', exact: true}).click();
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Python');
    await expect.poll(() => editorInfo(page, preambleKey)).toMatchObject({value: 'shared = 40\nshared + 2', language: 'python'});
});

test('native menu routing targets modal Python editors and cannot open a second naming dialog', async ({page}) => {
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await settingsSection(page, 'Python');
    await edit(page, preambleKey, 'helper = 42');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('find'));
    await expect(page.getByTestId('python-preamble-editor').locator('.find-widget.visible')).toBeVisible();
    await page.keyboard.press('Escape');
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).focus(), preambleKey);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('select-all'));
    expect(await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        return editor.getModel().getValueInRange(editor.getSelection());
    }, preambleKey)).toBe('helper = 42');
    await page.getByRole('button', {name: 'Done', exact: true}).click();
    await add(page, 'answer', 'text', '42');
    await tokenAction(page, 'answer', 'Rename');
    await page.evaluate(() => {
        (window as any).__MAKEPROJECT_LAB__.menuAction('new-project');
        (window as any).__MAKEPROJECT_LAB__.requestClose();
    });
    await expect(page.getByRole('dialog')).toHaveCount(1);
    await expect(page.getByRole('dialog', {name: 'Rename token', exact: true})).toBeVisible();
});
