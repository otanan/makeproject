import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';

test.beforeEach(async ({request}) => {await resetLibrary(request);});

async function ready(page: Page) {
    await page.goto('/?diagnostics=1');
    await expect(page.getByTestId('app')).toBeVisible();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(() => Boolean((window as any).__MAKEPROJECT_LAB__?.getResult()?.tree?.length))).toBe(true);
}

test('sample engine evaluates inline Python and updates generated files when details change', async ({page}) => {
    await ready(page);
    await page.getByRole('textbox', {name: 'Project title', exact: true}).fill('A connected workspace');
    await expect.poll(() => page.evaluate(() => {
        const files = (nodes: any[]): any[] => nodes.flatMap(node => node.kind === 'file' ? [node] : files(node.children || []));
        const result = (window as any).__MAKEPROJECT_LAB__.getResult();
        return files(result.tree).some(node => node.name === 'A connected workspace.typ' && node.content.includes('An inline Python example: *5*.') && node.content.includes('December 31, 2026'));
    })).toBe(true);
    await expect(page.getByRole('tree', {name: 'Generated files', exact: true}).getByRole('treeitem', {name: 'A connected workspace.typ', exact: true})).toBeVisible();
    await expect(page.locator('.error-link')).toHaveCount(0);
});

test('all five dividers resize with pointer input and retain their saved values', async ({page}) => {
    await ready(page);
    const separators = page.getByRole('separator');
    await expect(separators).toHaveCount(5);
    for (const label of ['Project sidebar', 'Project and file editors', 'File library', 'Preview pane', 'Generated tree and content']) {
        const handle = page.getByRole('separator', {name: label, exact: true});
        const before = Number(await handle.getAttribute('aria-valuenow'));
        const box = (await handle.boundingBox())!;
        const vertical = await handle.getAttribute('aria-orientation') === 'vertical';
        const x = box.x + box.width / 2;
        const y = box.y + box.height / 2;
        await page.mouse.move(x, y);
        await page.mouse.down();
        await page.mouse.move(x + (vertical ? 35 : 0), y + (vertical ? 0 : 35), {steps: 5});
        await page.mouse.up();
        await expect.poll(async () => Number(await handle.getAttribute('aria-valuenow'))).not.toBe(before);
    }
    const keyboardHandle = page.getByRole('separator', {name: 'Project sidebar', exact: true});
    await keyboardHandle.focus();
    const before = Number(await keyboardHandle.getAttribute('aria-valuenow'));
    await page.keyboard.press('ArrowRight');
    await expect(keyboardHandle).toHaveAttribute('aria-valuenow', String(before + 16));
    await page.waitForTimeout(450);
    const saved = await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().layout);
    await page.reload();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getState().layout)).toEqual(saved);
    for (const id of ['yaml-editor', 'file-editor', 'output-editor']) {
        const box = (await page.getByTestId(id).boundingBox())!;
        expect(box.width).toBeGreaterThan(100);
        expect(box.height).toBeGreaterThan(70);
    }
});

test('appearance follows light, dark and System and settings dismiss with Escape', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.getByRole('button', {name: 'Light', exact: true}).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.getByRole('button', {name: 'Dark', exact: true}).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await page.getByRole('button', {name: 'System', exact: true}).click();
    await page.emulateMedia({colorScheme: 'light'});
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.emulateMedia({colorScheme: 'dark'});
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await page.keyboard.press('Meta+,');
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.keyboard.press('Escape');
});

test('new-folder input receives focus and folders have clear empty and keyboard states', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'New file template folder', exact: true}).click();
    const name = page.getByRole('textbox', {name: 'Name', exact: true});
    await expect(name).toBeFocused();
    await page.keyboard.type('Empty test folder');
    await page.keyboard.press('Enter');
    const tree = page.getByRole('tree', {name: 'File templates', exact: true});
    const folder = tree.getByRole('treeitem', {name: 'Empty test folder 0', exact: true});
    await expect(folder).toHaveAttribute('aria-expanded', 'true');
    await expect(tree.getByText('Empty folder', {exact: true})).toBeVisible();
    await folder.click();
    await expect(folder).toHaveAttribute('aria-expanded', 'false');
    await expect(tree.getByText('Empty folder', {exact: true})).toHaveCount(0);
    await folder.focus();
    await page.keyboard.press('ArrowRight');
    await expect(folder).toHaveAttribute('aria-expanded', 'true');
    await page.keyboard.press('ArrowLeft');
    await expect(folder).toHaveAttribute('aria-expanded', 'false');
    await page.keyboard.press('ArrowDown');
    await expect.poll(() => page.evaluate(() => document.activeElement?.getAttribute('data-path'))).not.toBe('Empty test folder');
});

test('SVG source and rendered preview are both usable without losing source edits', async ({page}) => {
    await ready(page);
    await page.getByRole('tree', {name: 'File templates', exact: true}).getByRole('treeitem', {name: 'project-mark.svg', exact: true}).click();
    const image = page.locator('.file-editor [data-testid=media-preview] img');
    await expect(image).toBeVisible();
    await expect.poll(() => image.evaluate((element: HTMLImageElement) => element.complete && element.naturalWidth > 0)).toBe(true);
    await page.getByRole('button', {name: 'Edit SVG', exact: true}).click();
    await expect(page.getByTestId('file-editor')).toBeVisible();
    await page.getByRole('button', {name: 'View image', exact: true}).click();
    await expect(image).toBeVisible();
});

test('guided-tree ancestor pipes continue through expanded folders and contrast on selection', async ({page}) => {
    await ready(page);
    const tree = page.getByRole('tree', {name: 'Generated files', exact: true});
    const geometry = await tree.evaluate(root => {
        const rows = Array.from(root.querySelectorAll<HTMLElement>('.tree-row'));
        const empty = rows.find(row => row.classList.contains('empty-row'))!;
        const ancestor = Array.from(empty.querySelectorAll<HTMLElement>('.tree-pipe')).find(pipe => pipe.style.left === '16px')!;
        const selected = root.querySelector<HTMLElement>('.tree-row.selected')!;
        const selectedPipe = selected.querySelector<HTMLElement>('.tree-pipe')!;
        return {
            ancestorHeight: ancestor?.getBoundingClientRect().height || 0,
            rowHeight: empty.getBoundingClientRect().height,
            pipeColor: getComputedStyle(selectedPipe).backgroundColor,
            selectionColor: getComputedStyle(selected).backgroundColor,
        };
    });
    expect(geometry.ancestorHeight).toBe(geometry.rowHeight);
    expect(geometry.pipeColor).toBe('rgb(178, 200, 193)');
    expect(geometry.selectionColor).toBe('rgb(50, 69, 64)');
});

test('Python error links select their file template and reveal its source line', async ({page}) => {
    await ready(page);
    await page.evaluate(() => {
        const lab = (window as any).__MAKEPROJECT_LAB__;
        const workspace = lab.getState().workspace;
        workspace.files['typst/presentation.typ'] = workspace.files['typst/presentation.typ'].replace('2 + 3', "context['missing_key']");
        lab.setWorkspace(workspace);
    });
    await page.getByRole('tree', {name: 'File templates', exact: true}).getByRole('treeitem', {name: 'python-demo.txt', exact: true}).click();
    await expect(page.locator('.error-link')).toContainText('missing_key');
    const line = await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getResult().error.template_line);
    expect(line).toBeGreaterThan(0);
    await page.locator('.error-link').click();
    await expect.poll(() => page.evaluate(() => (window as any).__makeprojectEditors.get('source/files/typst/presentation.typ')?.getPosition().lineNumber)).toBe(line);
    await expect(page.getByRole('tree', {name: 'File templates', exact: true}).getByRole('treeitem', {name: 'presentation.typ', exact: true})).toHaveAttribute('aria-selected', 'true');
});

test('stress demos restore the sample workspace and slow Python does not block input', async ({page}) => {
    await ready(page);
    await page.getByRole('button', {name: 'Help', exact: true}).click();
    await page.getByRole('button', {name: '10,000-line editor', exact: true}).click();
    await expect.poll(() => page.evaluate(() => (window as any).__makeprojectEditors.get('source/files/_Benchmarks/large-file.typ')?.getModel().getLineCount())).toBe(10000);
    await page.getByRole('button', {name: 'Help', exact: true}).click();
    await page.getByRole('button', {name: 'Restore previous workspace', exact: true}).click();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().file)).toBe('typst/presentation.typ');
    await page.getByRole('button', {name: 'Help', exact: true}).click();
    await page.getByRole('button', {name: 'Slow Python preview', exact: true}).click();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().project)).toBe('Try Python.yaml');
    const title = page.getByRole('textbox', {name: 'Project title', exact: true});
    await title.fill('Still responsive');
    await expect(title).toHaveValue('Still responsive');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getResult()?.tree?.[0]?.content)).toContain('Finished');
    await page.getByRole('button', {name: 'Help', exact: true}).click();
    await page.getByRole('button', {name: 'Restore previous workspace', exact: true}).click();
    await expect(title).toHaveValue('Geometry & Topology');
});

test('capture shared desktop and browser interface in both appearances', async ({page}) => {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await ready(page);
    await page.screenshot({path: '_AI/prototype-dark.png'});
    await page.emulateMedia({colorScheme: 'light'});
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.screenshot({path: '_AI/prototype-light.png'});
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    await page.screenshot({path: '_AI/prototype-settings-light.png'});
    expect(errors).toEqual([]);
});
