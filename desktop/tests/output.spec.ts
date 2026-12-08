import {expect, test, type Page} from '@playwright/test';
import {mkdtemp, readFile, readdir, rm, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {resetLibrary} from './libraryFixture';

const key = 'source/projects/Typst/Presentation.yaml';
test.beforeEach(async ({request}) => {await resetLibrary(request);});

async function ready(page: Page, yaml: string) {
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(key => !!(window as any).__makeprojectEditors?.has(key), key)).toBe(true);
    await page.evaluate(({key, yaml}) => (window as any).__makeprojectEditors.get(key).setValue(yaml), {key, yaml});
}

async function generate(page: Page, destination: string) {
    await page.getByRole('button', {name: 'Generate project…', exact: true}).click();
    await page.getByRole('textbox', {name: 'Destination folder', exact: true}).fill(destination);
    await page.getByRole('button', {name: 'Generate', exact: true}).click();
}

test('mixed conflict choices preserve skipped files, replace only approved files and keep both versions', async ({page}) => {
    const destination = await mkdtemp('/private/tmp/makeproject-output-ui-');
    try {
        for (const name of ['replace.txt', 'skip.txt', 'both.txt']) await writeFile(join(destination, name), `existing ${name}`);
        await ready(page, '- file: replace.txt\n  content: "new {mp.py: 2 + 3}"\n- file: skip.txt\n  content: new skip\n- file: both.txt\n  content: new both\n');
        await generate(page, destination);
        await expect(page.getByRole('region', {name: 'Existing files'})).toBeVisible();
        expect(await readFile(join(destination, 'replace.txt'), 'utf8')).toBe('existing replace.txt');
        await page.getByRole('combobox', {name: 'Action for replace.txt'}).selectOption('overwrite');
        await page.getByRole('combobox', {name: 'Action for skip.txt'}).selectOption('skip');
        await page.getByRole('combobox', {name: 'Action for both.txt'}).selectOption('keep-both');
        // Changing the editor after the review must not change the rendered plan.
        await page.evaluate(key => (window as any).__makeprojectEditors.get(key).setValue('- file: surprise.txt\n  content: changed\n'), key);
        await page.getByRole('button', {name: 'Continue', exact: true}).click();
        await expect(page.getByRole('dialog')).toHaveCount(0);
        expect(await readFile(join(destination, 'replace.txt'), 'utf8')).toBe('new 5');
        expect(await readFile(join(destination, 'skip.txt'), 'utf8')).toBe('existing skip.txt');
        expect(await readFile(join(destination, 'both.txt'), 'utf8')).toBe('existing both.txt');
        const names = await readdir(destination);
        const copy = names.find(name => name.startsWith('both') && name !== 'both.txt')!;
        expect(await readFile(join(destination, copy), 'utf8')).toBe('new both');
        expect(names).not.toContain('surprise.txt');
    } finally {await rm(destination, {recursive: true, force: true});}
});

test('Escape cancels a conflict review without touching output', async ({page}) => {
    const destination = await mkdtemp('/private/tmp/makeproject-output-ui-');
    try {
        await writeFile(join(destination, 'existing.txt'), 'keep me');
        await ready(page, '- file: existing.txt\n  content: replace me\n');
        await generate(page, destination);
        await expect(page.getByRole('region', {name: 'Existing files'})).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(page.getByRole('dialog')).toHaveCount(0);
        expect(await readdir(destination)).toEqual(['existing.txt']);
        expect(await readFile(join(destination, 'existing.txt'), 'utf8')).toBe('keep me');
    } finally {await rm(destination, {recursive: true, force: true});}
});

test('cancelling slow Python leaves the service usable and destination empty', async ({page}) => {
    const destination = await mkdtemp('/private/tmp/makeproject-output-ui-');
    try {
        await ready(page, '- file: slow.txt\n  content: "{mp.py: (__import__(\'time\').sleep(20), \'done\')[1]}"\n');
        await generate(page, destination);
        await expect(page.getByText('Rendering templates…', {exact: true})).toBeVisible();
        await page.getByRole('button', {name: 'Cancel', exact: true}).click();
        await expect(page.getByRole('dialog')).toHaveCount(0);
        expect(await readdir(destination)).toEqual([]);
        await page.getByRole('button', {name: 'Save templates', exact: true}).click();
        await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
    } finally {await rm(destination, {recursive: true, force: true});}
});

test('generate selection exports only the chosen nested folder and retains empty folders', async ({page}) => {
    const destination = await mkdtemp('/private/tmp/makeproject-output-ui-');
    try {
        await ready(page, '- root:\n  - chosen:\n    - empty: []\n    - file: a.txt\n      content: "{mp.py: 6 * 7}"\n  - file: excluded.txt\n    content: not selected\n');
        const tree = page.getByRole('tree', {name: 'Generated files', exact: true});
        const folder = tree.locator('[data-path="root/chosen"]');
        await expect(folder).toBeVisible();
        await folder.click({button: 'right'});
        await expect(page.getByRole('menuitem', {name: 'Rename…'})).toHaveCount(0);
        await page.getByRole('menuitem', {name: 'Generate selection…', exact: true}).click();
        await page.getByRole('textbox', {name: 'Destination folder', exact: true}).fill(destination);
        await page.getByRole('button', {name: 'Generate', exact: true}).click();
        await expect(page.getByRole('dialog')).toHaveCount(0);
        expect(await readdir(destination)).toEqual(['chosen']);
        expect(await readFile(join(destination, 'chosen/a.txt'), 'utf8')).toBe('42');
        expect(await readdir(join(destination, 'chosen/empty'))).toEqual([]);
    } finally {await rm(destination, {recursive: true, force: true});}
});

test('library exports source drafts and binary bytes without evaluating Python', async ({page}) => {
    const destination = await mkdtemp('/private/tmp/makeproject-output-ui-');
    try {
        await ready(page, '- file: output.txt\n  content: output\n');
        await page.evaluate(() => {
            const api = (window as any).__MAKEPROJECT_LAB__;
            const workspace = api.getState().workspace;
            workspace.files['Export/source.txt'] = 'raw {mp.py: 2 + 3}';
            workspace.binaryFiles = {...workspace.binaryFiles, 'Export/picture.png': btoa(String.fromCharCode(0, 255, 10, 128))};
            workspace.folders.push('Export', 'Export/empty');
            api.setWorkspace(workspace);
        });
        const folder = page.getByRole('tree', {name: 'File templates', exact: true}).locator('[data-path="Export"]');
        await folder.click({button: 'right'});
        await page.getByRole('menuitem', {name: 'Export source…', exact: true}).click();
        await page.getByRole('textbox', {name: 'Destination folder', exact: true}).fill(destination);
        await page.getByRole('button', {name: 'Export', exact: true}).click();
        await expect(page.getByRole('dialog')).toHaveCount(0);
        expect(await readFile(join(destination, 'Export/source.txt'), 'utf8')).toBe('raw {mp.py: 2 + 3}');
        expect([...await readFile(join(destination, 'Export/picture.png'))]).toEqual([0, 255, 10, 128]);
        expect(await readdir(join(destination, 'Export/empty'))).toEqual([]);
        expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
    } finally {await rm(destination, {recursive: true, force: true});}
});

test('lost commit response reconciles the same job without generating duplicate copies', async ({page}) => {
    const destination = await mkdtemp('/private/tmp/makeproject-output-ui-');
    try {
        await ready(page, '- file: once.txt\n  content: once\n');
        let commits = 0;
        await page.route('**/api/library', async route => {
            if (route.request().postDataJSON().action !== 'output_commit') {await route.continue(); return;}
            commits++;
            await route.fetch();
            await route.abort();
        });
        await generate(page, destination);
        await expect(page.getByRole('dialog')).toHaveCount(0);
        expect(commits).toBe(1);
        expect(await readdir(destination)).toEqual(['once.txt']);
        expect(await readFile(join(destination, 'once.txt'), 'utf8')).toBe('once');
    } finally {await rm(destination, {recursive: true, force: true});}
});
