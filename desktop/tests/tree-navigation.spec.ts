import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';

const tree = (page: Page, name: string) => page.getByRole('tree', {name, exact: true});
const row = (page: Page, name: string, path: string) => tree(page, name).locator(`[data-path="${path}"]`);
const state = (page: Page) => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState());
const editorValue = (page: Page, key: string) => page.evaluate(key => (window as any).__makeprojectEditors.get(key)?.getValue(), key);

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getPending())).toBe(false);
});

test('project arrows activate the next editor immediately and preserve Details and source undo', async ({page}) => {
    const selected = row(page, 'Project templates', 'Typst/Presentation.yaml');
    const next = row(page, 'Project templates', 'Typst/Research proposal.yaml');
    const modelKey = 'source/projects/Typst/Presentation.yaml';
    await expect(selected).toHaveAttribute('aria-selected', 'true');
    await page.getByRole('textbox', {name: 'Project title', exact: true}).fill('Keyboard presentation');
    await page.getByRole('textbox', {name: 'Subtitle', exact: true}).fill('Keep these details');
    const before = await editorValue(page, modelKey);
    await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.pushUndoStop();
        editor.executeEdits('navigation-test', [{range: {startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: 1}, text: '# Keyboard draft\n'}]);
        editor.pushUndoStop();
    }, modelKey);
    await selected.focus();
    await page.keyboard.press('ArrowDown');
    await expect(next).toBeFocused();
    await expect(next).toHaveAttribute('aria-selected', 'true');
    await expect(selected).toHaveAttribute('aria-selected', 'false');
    await expect.poll(async () => (await state(page)).project).toBe('Typst/Research proposal.yaml');
    await expect.poll(() => editorValue(page, 'source/projects/Typst/Research proposal.yaml')).toContain('# Research proposal');
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).toHaveValue('');

    await page.keyboard.press('ArrowUp');
    await expect(selected).toBeFocused();
    await expect(selected).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('textbox', {name: 'Project title', exact: true})).toHaveValue('Keyboard presentation');
    await expect(page.getByRole('textbox', {name: 'Subtitle', exact: true})).toHaveValue('Keep these details');
    await expect.poll(() => editorValue(page, modelKey)).toBe(`# Keyboard draft\n${before}`);
    await page.evaluate(key => (window as any).__makeprojectEditors.get(key).trigger('navigation-test', 'undo', null), modelKey);
    await expect.poll(() => editorValue(page, modelKey)).toBe(before);
    await expect.poll(async () => (await state(page)).workspace.projects['Typst/Presentation.yaml']).toBe(before);

    await selected.focus();
    await page.keyboard.press('End');
    await expect(row(page, 'Project templates', 'Try Python.yaml')).toBeFocused();
    await expect.poll(async () => (await state(page)).project).toBe('Try Python.yaml');
    await expect.poll(() => editorValue(page, 'source/projects/Try Python.yaml')).toContain('template: python-demo.txt');
    await page.keyboard.press('Home');
    await expect(row(page, 'Project templates', 'LaTeX')).toBeFocused();
    await expect.poll(async () => (await state(page)).project).toBe('Try Python.yaml');
    await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('file arrows and End open source content without Enter and retain visible keyboard focus', async ({page}) => {
    const presentation = row(page, 'File templates', 'typst/presentation.typ');
    const proposal = row(page, 'File templates', 'typst/proposal.typ');
    await presentation.focus();
    await page.keyboard.press('ArrowDown');
    await expect(proposal).toBeFocused();
    await expect(proposal).toHaveAttribute('aria-selected', 'true');
    await expect(presentation).toHaveAttribute('aria-selected', 'false');
    await expect.poll(async () => (await state(page)).file).toBe('typst/proposal.typ');
    await expect.poll(() => editorValue(page, 'source/files/typst/proposal.typ')).toContain('Describe the central question');
    expect(await proposal.evaluate(element => getComputedStyle(element).outlineStyle)).not.toBe('none');

    await page.keyboard.press('ArrowUp');
    await expect(presentation).toBeFocused();
    await expect(presentation).toHaveAttribute('aria-selected', 'true');
    await expect.poll(() => editorValue(page, 'source/files/typst/presentation.typ')).toContain('A useful starting point');
    await page.keyboard.press('End');
    await expect(row(page, 'File templates', 'python-demo.txt')).toBeFocused();
    await expect.poll(async () => (await state(page)).file).toBe('python-demo.txt');
    await expect.poll(() => editorValue(page, 'source/files/python-demo.txt')).toContain('Arithmetic: {mp.py: 2 + 3}');
    await page.keyboard.press('ArrowUp');
    await expect(row(page, 'File templates', '.gitignore')).toHaveAttribute('aria-selected', 'true');
    await expect.poll(() => editorValue(page, 'source/files/.gitignore')).toBe('.DS_Store\n*.pdf\n');
});

test('generated-file navigation changes the actual preview content immediately', async ({page}) => {
    const generated = tree(page, 'Generated files');
    const base = generated.locator('[data-path$="/preamble/base.typ"]');
    const colors = generated.locator('[data-path$="/preamble/colors.typ"]');
    await base.click();
    const baseKey = `preview/output/${await base.getAttribute('data-path')}`;
    const colorsKey = `preview/output/${await colors.getAttribute('data-path')}`;
    await expect.poll(() => editorValue(page, baseKey)).toContain('A minimal presentation layout');
    await page.keyboard.press('ArrowDown');
    await expect(colors).toBeFocused();
    await expect(colors).toHaveAttribute('aria-selected', 'true');
    await expect(base).toHaveAttribute('aria-selected', 'false');
    await expect(page.locator('.output-pane .editor-heading strong')).toHaveText('colors.typ');
    await expect.poll(() => editorValue(page, colorsKey)).toContain('#let project-colors');
    await page.keyboard.press('ArrowUp');
    await expect(base).toBeFocused();
    await expect(base).toHaveAttribute('aria-selected', 'true');
    await expect.poll(() => editorValue(page, baseKey)).toContain('A minimal presentation layout');
});

test('folders only expand explicitly, empty placeholders are skipped, and Right activates file children', async ({page}) => {
    const presentation = row(page, 'File templates', 'typst/presentation.typ');
    const archive = row(page, 'File templates', '_Archive');
    const assets = row(page, 'File templates', 'assets');
    const mark = row(page, 'File templates', 'assets/project-mark.svg');
    await presentation.focus();
    await page.keyboard.press('Home');
    await expect(archive).toBeFocused();
    await expect(archive).toHaveAttribute('aria-expanded', 'false');
    await expect(presentation).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('ArrowRight');
    await expect(archive).toHaveAttribute('aria-expanded', 'true');
    const placeholder = tree(page, 'File templates').locator('[data-path="_Archive/:empty"]');
    await expect(placeholder).toHaveAttribute('role', 'presentation');
    await page.keyboard.press('ArrowRight');
    await expect(archive).toBeFocused();
    await expect(presentation).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('ArrowDown');
    await expect(assets).toBeFocused();
    await expect(assets).toHaveAttribute('aria-expanded', 'true');
    await expect(presentation).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('ArrowRight');
    await expect(mark).toBeFocused();
    await expect(mark).toHaveAttribute('aria-selected', 'true');
    await expect(page.locator('.file-editor [data-testid="media-preview"] img')).toBeVisible();
    await page.keyboard.press('ArrowLeft');
    await expect(assets).toBeFocused();
    await expect(assets).toHaveAttribute('aria-expanded', 'true');
    await expect(mark).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('ArrowLeft');
    await expect(assets).toHaveAttribute('aria-expanded', 'false');
    await expect.poll(async () => (await state(page)).file).toBe('assets/project-mark.svg');
    await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('navigation at an already selected file does not reactivate or reset its source view', async ({page}) => {
    await page.getByRole('textbox', {name: 'Search file templates', exact: true}).fill('project-mark');
    const mark = row(page, 'File templates', 'assets/project-mark.svg');
    await mark.click();
    await page.getByRole('button', {name: 'Edit SVG', exact: true}).click();
    await expect(page.getByTestId('file-editor')).toBeVisible();
    await mark.focus();
    await page.keyboard.press('End');
    await page.keyboard.press('ArrowDown');
    await expect(mark).toBeFocused();
    await expect(mark).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('file-editor')).toBeVisible();
    await expect(page.getByRole('button', {name: 'View image', exact: true})).toBeVisible();
});

test('returning to an error location with arrows keeps focus in the tree', async ({page}) => {
    const presentation = row(page, 'File templates', 'typst/presentation.typ');
    const proposal = row(page, 'File templates', 'typst/proposal.typ');
    const key = 'source/files/typst/presentation.typ';
    await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.executeEdits('navigation-test', [{range: {startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: 1}, text: '{mp.py: 1 / 0}\n'}]);
    }, key);
    await expect(page.locator('.error-link')).toContainText('division by zero');
    await page.locator('.error-link').click();
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key)?.hasTextFocus(), key)).toBe(true);
    await presentation.focus();
    await page.keyboard.press('ArrowDown');
    await expect(proposal).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('ArrowUp');
    await expect(presentation).toHaveAttribute('aria-selected', 'true');
    // Model activation must finish before checking that an old error reveal did
    // not replay and move focus out of the tree into the editor.
    await expect.poll(() => editorValue(page, key)).toContain('{mp.py: 1 / 0}');
    await expect(presentation).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expect(proposal).toBeFocused();
    await expect(proposal).toHaveAttribute('aria-selected', 'true');
});
