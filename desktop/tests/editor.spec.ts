import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';

const yamlKey = 'source/projects/Typst/Presentation.yaml';
const fileKey = 'source/files/typst/presentation.typ';

async function prepareEditor(page: Page, key: string, value: string, lineNumber = 1, column?: number) {
    await page.evaluate(({key, value, lineNumber, column}) => {
        const registry = (window as any).__makeprojectEditors as Map<string, any>;
        const editor = registry.get(key);
        if (!editor) throw new Error(`Editor not available: ${key}`);
        editor.setValue(value);
        editor.setPosition({lineNumber, column: column ?? editor.getModel().getLineMaxColumn(lineNumber)});
        editor.focus();
    }, {key, value, lineNumber, column});
}

async function valueOf(page: Page, key: string) {
    return page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), key);
}

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(key => Boolean((window as any).__makeprojectEditors?.has(key)), yamlKey)).toBe(true);
});

test('completion filters in place below the caret and accepts with arrow keys and Enter', async ({page}) => {
    await prepareEditor(page, yamlKey, '- template: typst/p');
    await page.keyboard.press('Control+Space');
    const popup = page.locator('.suggest-widget.visible');
    await expect(popup).toBeVisible();
    await expect(popup).toContainText('typst/presentation.typ');
    const caretBottom = await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        const caret = editor.getScrolledVisiblePosition(editor.getPosition());
        return editor.getDomNode().getBoundingClientRect().top + caret.top + caret.height;
    }, yamlKey);
    expect((await popup.boundingBox())!.y).toBeGreaterThanOrEqual(caretBottom - 1);
    await page.evaluate(() => {
        const node = document.querySelector('.suggest-widget.visible')!;
        (window as any).__observedSuggestNode = node;
        (window as any).__suggestHidden = false;
        const observer = new MutationObserver(() => {
            if (!node.isConnected || !node.classList.contains('visible')) (window as any).__suggestHidden = true;
        });
        observer.observe(node, {attributes: true, attributeFilter: ['class', 'style']});
        (window as any).__suggestObserver = observer;
    });
    await page.keyboard.type('r', {delay: 60});
    await expect(popup).toContainText('typst/proposal.typ');
    await page.waitForTimeout(150);
    expect(await page.evaluate(() => !(window as any).__suggestHidden && (window as any).__observedSuggestNode === document.querySelector('.suggest-widget.visible'))).toBe(true);
    const first = await popup.locator('.monaco-list-row.focused').innerText();
    await page.keyboard.press('ArrowDown');
    await expect.poll(() => popup.locator('.monaco-list-row.focused').innerText()).not.toBe(first);
    const selected = (await popup.locator('.monaco-list-row.focused').innerText()).split('\n')[0];
    await page.keyboard.press('Enter');
    await expect(popup).toBeHidden();
    expect(await valueOf(page, yamlKey)).toBe(`- template: ${selected}`);
    await page.evaluate(() => (window as any).__suggestObserver.disconnect());
});

test('Cmd+F, Cmd+D, comment toggle, undo and redo use real editor commands', async ({page}) => {
    await prepareEditor(page, fileKey, 'alpha beta alpha\nsecond line', 1, 1);
    await page.keyboard.press('Meta+f');
    await expect(page.locator('.find-widget.visible')).toBeVisible();
    await page.keyboard.press('Escape');
    await page.keyboard.press('Meta+d');
    await page.keyboard.press('Meta+d');
    expect(await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getSelections().length, fileKey)).toBe(2);
    await page.keyboard.insertText('gamma');
    expect(await valueOf(page, fileKey)).toBe('gamma beta gamma\nsecond line');
    await page.keyboard.press('Meta+z');
    expect(await valueOf(page, fileKey)).toBe('alpha beta alpha\nsecond line');
    await page.keyboard.press('Meta+Shift+z');
    expect(await valueOf(page, fileKey)).toBe('gamma beta gamma\nsecond line');
    await prepareEditor(page, fileKey, 'a line', 1, 1);
    await page.keyboard.press('Meta+/');
    expect(await valueOf(page, fileKey)).toBe('// a line');
    await page.keyboard.press('Meta+/');
    expect(await valueOf(page, fileKey)).toBe('a line');
});

test('file selection preserves undo history and cursor position', async ({page}) => {
    await prepareEditor(page, fileKey, 'first\nsecond', 2, 7);
    await page.keyboard.insertText(' change');
    const files = page.getByRole('tree', {name: 'File templates', exact: true});
    await files.getByRole('treeitem', {name: 'python-demo.txt', exact: true}).click();
    await expect.poll(() => page.evaluate(key => !(window as any).__makeprojectEditors.has(key), fileKey)).toBe(true);
    await files.getByRole('treeitem', {name: 'presentation.typ', exact: true}).click();
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.has(key), fileKey)).toBe(true);
    expect(await valueOf(page, fileKey)).toBe('first\nsecond change');
    expect(await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getPosition().lineNumber, fileKey)).toBe(2);
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).focus(), fileKey);
    await page.keyboard.press('Meta+z');
    expect(await valueOf(page, fileKey)).toBe('first\nsecond');
});

test('switching resource tabs preserves editor cursor, content and undo', async ({page}) => {
    await prepareEditor(page, fileKey, 'first line\nsecond line', 2, 12);
    await page.keyboard.insertText(' changed');
    await expect.poll(() => valueOf(page, fileKey)).toBe('first line\nsecond line changed');
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getPosition().column, fileKey)).toBe(20);
    const position = await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getPosition(), fileKey);
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await expect.poll(() => page.evaluate(key => !(window as any).__makeprojectEditors.has(key), fileKey)).toBe(true);
    await page.getByRole('tab', {name: 'File templates', exact: true}).click();
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.has(key), fileKey)).toBe(true);
    expect(await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getPosition(), fileKey)).toEqual(position);
    expect(await valueOf(page, fileKey)).toBe('first line\nsecond line changed');
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).focus(), fileKey);
    await page.keyboard.press('Meta+z');
    expect(await valueOf(page, fileKey)).toBe('first line\nsecond line');
});
