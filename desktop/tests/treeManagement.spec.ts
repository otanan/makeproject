import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';

const fileTree = (page: Page) => page.getByRole('tree', {name: 'File templates', exact: true});
const folder = (page: Page, path: string) => fileTree(page).locator(`[data-path="${path}"]`);

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect(folder(page, 'typst')).toHaveAttribute('aria-expanded', 'true');
});

test('folder toggles remain immediate and only deliberate name double clicks rename', async ({page}) => {
    const row = folder(page, 'typst');
    await row.locator('.tree-name').click();
    await expect(row).toHaveAttribute('aria-expanded', 'false');
    await page.waitForTimeout(325);
    await row.locator('.tree-name').click();
    await expect(row).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await page.waitForTimeout(325);
    await row.locator('.tree-name').dblclick({delay: 80});
    await expect(page.getByRole('dialog', {name: 'Rename folder', exact: true})).toBeVisible();
    await expect(page.getByRole('textbox', {name: 'Name', exact: true})).toBeFocused();
    await page.keyboard.press('Escape');
    await row.locator('.tree-chevron').dblclick({delay: 80});
    await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('context actions support keyboard navigation and focus the new-name field', async ({page}) => {
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getResult()?.tree?.length || 0)).toBeGreaterThan(0);
    const row = folder(page, 'typst');
    await row.click({button: 'right'});
    const menu = page.getByRole('menu', {name: 'Library actions'});
    await expect(menu).toBeVisible();
    await page.screenshot({path: '_AI/migration-02/library-context-menu.png'});
    await expect(page.getByRole('menuitem', {name: 'New file template…'})).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expect(page.getByRole('menuitem', {name: 'New folder…'})).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(menu).toHaveCount(0);
    const field = page.getByRole('textbox', {name: 'Name', exact: true});
    await expect(field).toBeFocused();
    await expect(field).toHaveValue('New folder');
    await page.keyboard.press('Escape');
    await row.focus();
    await page.keyboard.press('F2');
    await expect(page.getByRole('dialog', {name: 'Rename folder', exact: true})).toBeVisible();
});

test('context menu survives queued scroll notifications but closes when its source actually scrolls', async ({page}) => {
    const row = folder(page, 'python-demo.txt');
    await row.click({button: 'right'});
    const menu = page.getByRole('menu', {name: 'Library actions'});
    await expect(menu).toBeVisible();
    const before = await row.boundingBox();
    await row.evaluate(element => {
        // Scrolling an offscreen row into view can queue this notification
        // before right-click, delivering it after the menu has opened.
        element.closest('.tree-scroll')!.dispatchEvent(new Event('scroll'));
    });
    await expect(menu).toBeVisible();
    expect(await row.boundingBox()).toEqual(before);
    const moved = await row.evaluate(element => {
        const scroll = element.closest<HTMLElement>('.tree-scroll')!;
        const before = scroll.scrollTop;
        scroll.scrollTop = before > 0 ? 0 : scroll.scrollHeight;
        return scroll.scrollTop !== before;
    });
    expect(moved, 'The fixture must scroll the menu source').toBe(true);
    await expect(menu).toHaveCount(0);
});

test('dragging out highlights the destination siblings without selecting the hovered file', async ({page}) => {
    const source = folder(page, 'typst/presentation.typ');
    const target = folder(page, 'python-demo.txt');
    await expect(source).toHaveAttribute('aria-selected', 'true');
    const transfer = await page.evaluateHandle(() => new DataTransfer());
    await source.dispatchEvent('dragstart', {dataTransfer: transfer});
    await target.dispatchEvent('dragover', {dataTransfer: transfer});
    await expect(target).toHaveClass(/drop-target/);
    await expect(folder(page, 'assets')).toHaveClass(/drop-target/);
    await expect(folder(page, 'typst')).toHaveClass(/drop-target/);
    await expect(source).not.toHaveClass(/drop-target/);
    await expect(target).toHaveAttribute('aria-selected', 'false');
    await expect(source).toHaveAttribute('aria-selected', 'true');
    await expect(page.locator('.library-actions .drop-target')).toHaveCount(0);
    // Moving over the source itself clears the prior root target. It is not a merge.
    await source.dispatchEvent('dragover', {dataTransfer: transfer});
    await expect(fileTree(page).locator('.drop-target')).toHaveCount(0);
    await source.dispatchEvent('dragend', {dataTransfer: transfer});
    await transfer.dispose();
});

test('descendant and cross-library drops are rejected rather than using a stale target', async ({page}) => {
    const source = folder(page, 'typst');
    const transfer = await page.evaluateHandle(() => new DataTransfer());
    await source.dispatchEvent('dragstart', {dataTransfer: transfer});
    await folder(page, 'assets').dispatchEvent('dragover', {dataTransfer: transfer});
    await expect(folder(page, 'assets')).toHaveClass(/drop-target/);
    await folder(page, 'typst/preamble').dispatchEvent('dragover', {dataTransfer: transfer});
    await expect(fileTree(page).locator('.drop-target')).toHaveCount(0);
    await folder(page, 'typst/preamble').dispatchEvent('drop', {dataTransfer: transfer});
    await expect(folder(page, 'typst')).toBeVisible();
    await expect(page.locator('.library-error')).toHaveCount(0);
    const projects = page.getByRole('tree', {name: 'Project templates', exact: true});
    await projects.locator('[data-path="Typst"]').dispatchEvent('dragover', {dataTransfer: transfer});
    await expect(projects.locator('.drop-target')).toHaveCount(0);
    await source.dispatchEvent('dragend', {dataTransfer: transfer});
    await transfer.dispose();
});

test('external imports highlight the empty folder header, never its placeholder or controls', async ({page}) => {
    await page.evaluate(() => {
        const lab = (window as any).__MAKEPROJECT_LAB__;
        const workspace = lab.getState().workspace;
        workspace.folders.push('Empty import target');
        lab.setWorkspace(workspace);
    });
    const target = folder(page, 'Empty import target');
    await expect(target).toHaveAttribute('aria-expanded', 'true');
    const empty = folder(page, 'Empty import target/:empty');
    const transfer = await page.evaluateHandle(() => {
        const transfer = new DataTransfer();
        transfer.items.add(new File(['hello'], 'hello.txt', {type: 'text/plain'}));
        return transfer;
    });
    await empty.dispatchEvent('dragover', {dataTransfer: transfer});
    await expect(target).toHaveClass(/drop-target/);
    await expect(empty).not.toHaveClass(/drop-target/);
    await expect(empty).not.toHaveClass(/selected/);
    await expect(page.locator('.library-actions .drop-target')).toHaveCount(0);
    await fileTree(page).dispatchEvent('dragleave', {relatedTarget: null});
    await expect(target).not.toHaveClass(/drop-target/);
    await transfer.dispose();
});

test('generated tree stays read-only and an empty-folder ArrowRight cannot jump to a sibling', async ({page}) => {
    const generated = page.getByRole('tree', {name: 'Generated files', exact: true});
    await expect(generated.locator('[data-kind="folder"]').first()).toBeVisible();
    await generated.locator('[data-kind="folder"]').first().click({button: 'right'});
    await expect(page.getByRole('menu', {name: 'Generated file actions'})).toBeVisible();
    await expect(page.getByRole('menuitem', {name: 'Generate selection…'})).toBeVisible();
    await expect(page.getByRole('menuitem', {name: 'Rename…'})).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(generated.locator('[draggable="true"]')).toHaveCount(0);
    await page.evaluate(() => {
        const lab = (window as any).__MAKEPROJECT_LAB__;
        const workspace = lab.getState().workspace;
        workspace.folders.push('Empty keyboard target');
        lab.setWorkspace(workspace);
    });
    const row = folder(page, 'Empty keyboard target');
    await row.focus();
    await page.keyboard.press('ArrowRight');
    await expect(row).toBeFocused();
});

test('pointer drags use shared tint without invoking native HTML dragging and Escape cancels', async ({page}) => {
    const source = folder(page, 'typst/presentation.typ');
    const target = folder(page, 'python-demo.txt');
    await source.scrollIntoViewIfNeeded();
    await target.scrollIntoViewIfNeeded();
    const start = (await source.boundingBox())!;
    const end = (await target.boundingBox())!;
    await page.mouse.move(start.x + 90, start.y + start.height / 2);
    await page.mouse.down();
    await page.mouse.move(end.x + 70, end.y + end.height / 2, {steps: 12});
    await expect(page.locator('.tree-drag-ghost')).toHaveText('presentation.typ');
    await expect(target).toHaveClass(/drop-target/);
    await expect(target).toHaveAttribute('aria-selected', 'false');
    await expect(folder(page, 'typst')).toHaveAttribute('aria-expanded', 'true');
    await page.keyboard.press('Escape');
    await page.mouse.up();
    await expect(page.locator('.tree-drag-ghost')).toHaveCount(0);
    await expect(fileTree(page).locator('.drop-target')).toHaveCount(0);
    await expect(source).toBeVisible();
    await expect(source).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('pointer release outside the library cancels and does not activate toolbar buttons', async ({page}) => {
    const source = folder(page, 'typst/presentation.typ');
    const control = page.getByRole('button', {name: 'New file template folder', exact: true});
    const start = (await source.boundingBox())!;
    const end = (await control.boundingBox())!;
    await page.mouse.move(start.x + 90, start.y + start.height / 2);
    await page.mouse.down();
    await page.mouse.move(end.x + end.width / 2, end.y + end.height / 2, {steps: 12});
    await expect(fileTree(page).locator('.drop-target')).toHaveCount(0);
    await page.mouse.up();
    await expect(source).toBeVisible();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.locator('.tree-drag-ghost')).toHaveCount(0);
});
