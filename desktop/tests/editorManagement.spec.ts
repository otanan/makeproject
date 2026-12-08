import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';

const yamlKey = 'source/projects/Typst/Presentation.yaml';
const originalKey = 'source/files/typst/presentation.typ';
const renamedKey = 'source/files/typst/talk.typ';
const fileTree = (page: Page) => page.getByRole('tree', {name: 'File templates', exact: true});

async function renameFile(page: Page) {
    const file = fileTree(page).locator('[data-path="typst/presentation.typ"]');
    await file.focus();
    await page.keyboard.press('F2');
    await expect(page.getByRole('dialog', {name: 'Rename template'})).toBeVisible();
    await page.getByRole('textbox', {name: 'Name', exact: true}).fill('talk.typ');
    await page.getByRole('button', {name: 'Rename', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.has(key), renamedKey)).toBe(true);
}

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors?.has(key), originalKey)).toBe(true);
});

test('rename preserves file undo and YAML caret, and the old name can be reused with a fresh model', async ({page}) => {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    const before = await page.evaluate(({yamlKey, originalKey}) => {
        const editors = (window as any).__makeprojectEditors;
        const file = editors.get(originalKey);
        const model = file.getModel();
        const text = model.getValue();
        file.setPosition({lineNumber: 2, column: model.getLineMaxColumn(2)});
        file.pushUndoStop();
        file.executeEdits('typing', [{range: {startLineNumber: 2, startColumn: model.getLineMaxColumn(2), endLineNumber: 2, endColumn: model.getLineMaxColumn(2)}, text: ' // draft note'}]);
        file.pushUndoStop();
        const yaml = editors.get(yamlKey);
        const lines = yaml.getValue().split('\n');
        const line = lines.findIndex((line: string) => line.includes('template: typst/presentation.typ')) + 1;
        yaml.setPosition({lineNumber: line, column: yaml.getModel().getLineMaxColumn(line)});
        return {text, draft: file.getValue(), position: file.getPosition(), yamlPosition: yaml.getPosition(), uri: model.uri.toString()};
    }, {yamlKey, originalKey});
    await renameFile(page);
    const after = await page.evaluate(({yamlKey, renamedKey, originalKey}) => {
        const editors = (window as any).__makeprojectEditors;
        const file = editors.get(renamedKey);
        return {draft: file.getValue(), position: file.getPosition(), yamlPosition: editors.get(yamlKey).getPosition(), uri: file.getModel().uri.toString(), oldPresent: editors.has(originalKey)};
    }, {yamlKey, renamedKey, originalKey});
    expect(after.draft).toBe(before.draft);
    expect(after.position).toEqual(before.position);
    expect(after.uri).toBe(before.uri);
    expect(after.oldPresent).toBe(false);
    expect(after.yamlPosition).toEqual({...before.yamlPosition, column: before.yamlPosition.column + 'talk'.length - 'presentation'.length});
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).focus(), renamedKey);
    await page.keyboard.press('Meta+z');
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), renamedKey)).toBe(before.text);
    await page.getByRole('button', {name: 'New file template', exact: true}).click();
    await page.getByRole('textbox', {name: 'Name', exact: true}).fill('typst/presentation.typ');
    await page.getByRole('button', {name: 'Create', exact: true}).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.has(key), originalKey)).toBe(true);
    const recreated = await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        return {text: editor.getValue(), uri: editor.getModel().uri.toString()};
    }, originalKey);
    expect(recreated.uri).not.toBe(before.uri);
    expect(recreated.text).not.toContain('draft note');
    expect(recreated.text).not.toBe(before.text);
    expect(errors).toEqual([]);
});

test('refactoring an inactive project retains its cached cursor and applies references before reopening', async ({page}) => {
    const oldPosition = await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        const lines = editor.getValue().split('\n');
        const line = lines.findIndex((line: string) => line.includes('template: typst/presentation.typ')) + 1;
        editor.setPosition({lineNumber: line, column: editor.getModel().getLineMaxColumn(line)});
        return editor.getPosition();
    }, yamlKey);
    const projects = page.getByRole('tree', {name: 'Project templates', exact: true});
    await projects.locator('[data-path="Notes.yaml"]').click();
    await expect.poll(() => page.evaluate(key => !(window as any).__makeprojectEditors.has(key), yamlKey)).toBe(true);
    await renameFile(page);
    await projects.locator('[data-path="Typst/Presentation.yaml"]').click();
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.has(key), yamlKey)).toBe(true);
    expect(await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getPosition(), yamlKey)).toEqual({...oldPosition, column: oldPosition.column + 'talk'.length - 'presentation'.length});
    expect(await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), yamlKey)).toContain('template: typst/talk.typ');
});
