import {expect, test} from '@playwright/test';
import {mkdtemp, readFile, readdir, rm} from 'node:fs/promises';
import {join} from 'node:path';
import {resetLibrary} from './libraryFixture';

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
});

test('folder preferences survive reload, resource tabs and searches without dirtying templates', async ({page}) => {
    const tree = page.getByRole('tree', {name: 'File templates', exact: true});
    const folder = tree.locator('[data-path="typst"]');
    await expect(folder).toHaveAttribute('aria-expanded', 'true');
    await folder.locator('.tree-chevron').click();
    await expect(folder).toHaveAttribute('aria-expanded', 'false');
    await page.getByRole('textbox', {name: 'Search file templates', exact: true}).fill('presentation.typ');
    await expect(tree.locator('[data-path="typst/presentation.typ"]')).toBeVisible();
    await page.getByRole('textbox', {name: 'Search file templates', exact: true}).fill('');
    await expect(folder).toHaveAttribute('aria-expanded', 'false');
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await page.getByRole('tab', {name: 'File templates', exact: true}).click();
    await expect(folder).toHaveAttribute('aria-expanded', 'false');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(folder).toHaveAttribute('aria-expanded', 'false');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
});

test('renaming a collapsed folder retains its descendants and expansion preference', async ({page}) => {
    const tree = page.getByRole('tree', {name: 'File templates', exact: true});
    const folder = tree.locator('[data-path="typst"]');
    await folder.locator('.tree-chevron').click();
    await folder.click({button: 'right'});
    await page.getByRole('menuitem', {name: 'Rename…', exact: true}).click();
    await page.getByRole('textbox', {name: 'Name', exact: true}).fill('renamed');
    await page.getByRole('button', {name: 'Rename', exact: true}).click();
    await expect(tree.locator('[data-path="renamed"]')).toHaveAttribute('aria-expanded', 'false');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(tree.locator('[data-path="renamed"]')).toHaveAttribute('aria-expanded', 'false');
    await tree.locator('[data-path="renamed"] .tree-chevron').click();
    await expect(tree.locator('[data-path="renamed/presentation.typ"]')).toBeVisible();
});

test('generated tree expansion belongs to each project and survives reopening', async ({page}) => {
    await page.evaluate(() => {
        const api = (window as any).__MAKEPROJECT_LAB__;
        const workspace = api.getState().workspace;
        workspace.projects['Typst/Presentation.yaml'] = '- shared:\n  - child: []\n';
        workspace.projects['Other.yaml'] = '- shared:\n  - different: []\n';
        api.setWorkspace(workspace);
    });
    const folder = page.getByRole('tree', {name: 'Generated files', exact: true}).locator('[data-path="shared"]');
    await expect(folder).toHaveAttribute('aria-expanded', 'true');
    await folder.locator('.tree-chevron').click();
    await expect(folder).toHaveAttribute('aria-expanded', 'false');
    const projects = page.getByRole('tree', {name: 'Project templates', exact: true});
    await projects.locator('[data-path="Other.yaml"]').click();
    await expect(folder).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByRole('tree', {name: 'Generated files', exact: true}).locator('[data-path="shared/different"]')).toBeVisible();
    await projects.locator('[data-path="Typst/Presentation.yaml"]').click();
    await expect(folder).toHaveAttribute('aria-expanded', 'false');
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.flushDraft());
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(folder).toHaveAttribute('aria-expanded', 'false');
});

test('Generate file renders an unused template with current details and a chosen filename', async ({page}) => {
    const destination = await mkdtemp('/private/tmp/makeproject-standalone-ui-');
    try {
        await page.evaluate(() => {
            const api = (window as any).__MAKEPROJECT_LAB__;
            const workspace = api.getState().workspace;
            workspace.projects['Typst/Presentation.yaml'] = '- file: unrelated.txt\n  template: missing.txt\n';
            workspace.files['unused.txt'] = '{mp:title}|{mp:filename}|{mp.py: 6 * 7}';
            api.setWorkspace(workspace);
        });
        await page.getByRole('textbox', {name: 'Project title', exact: true}).fill('Chosen title');
        await page.getByRole('tree', {name: 'File templates', exact: true}).locator('[data-path="unused.txt"]').click({button: 'right'});
        await page.getByRole('menuitem', {name: 'Generate file…', exact: true}).click();
        const name = page.getByRole('textbox', {name: 'Output file name', exact: true});
        await expect(name).toBeFocused();
        await expect(name).toHaveValue('unused.txt');
        await name.fill('rendered.txt');
        await page.getByRole('textbox', {name: 'Destination folder', exact: true}).fill(destination);
        await page.getByRole('button', {name: 'Generate', exact: true}).click();
        await expect(page.getByRole('dialog')).toHaveCount(0);
        expect(await readdir(destination)).toEqual(['rendered.txt']);
        expect(await readFile(join(destination, 'rendered.txt'), 'utf8')).toBe('Chosen title|rendered.txt|42');
        expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['unused.txt'])).toBe('{mp:title}|{mp:filename}|{mp.py: 6 * 7}');
    } finally {await rm(destination, {recursive: true, force: true});}
});
