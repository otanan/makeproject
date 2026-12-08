import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';

const editorKey = (name: string) => `source/tokens/${encodeURIComponent(name)}.py`;

async function populate(page: Page, tokens: Record<string, {type: 'python' | 'text'; value: string}>) {
    await page.evaluate(tokens => {
        const app = (window as any).__MAKEPROJECT_LAB__;
        app.updateTokens({...app.getState().settings, custom_tokens: tokens});
    }, tokens);
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    await expect(page.getByRole('listbox', {name: 'Custom tokens', exact: true}).getByRole('option')).toHaveCount(Object.keys(tokens).length);
    await page.getByRole('option', {name: 'date', exact: true}).click();
    await expect(page.getByTestId('token-editor-date').locator('.monaco-editor')).toBeVisible();
}

async function editorGeometry(page: Page, name: string) {
    return page.evaluate(({key, name}) => {
        const editor = (window as any).__makeprojectEditors.get(key);
        const host = document.querySelector<HTMLElement>(`[data-testid="token-editor-${name}"]`)!;
        return {height: host.clientHeight, width: host.clientWidth, layoutWidth: editor?.getLayoutInfo().width || 0};
    }, {key: editorKey(name), name});
}

async function expectContained(page: Page) {
    const geometry = await page.locator('.token-detail').evaluate(detail => {
        const rect = detail.getBoundingClientRect();
        const pane = detail.parentElement!;
        const editor = detail.querySelector('.token-single-editor')!.getBoundingClientRect();
        return {
            overflow: pane.scrollWidth - pane.clientWidth,
            width: rect.width,
            editorWidth: editor.width,
            outside: Array.from(detail.querySelectorAll('.token-detail-heading button, .token-detail-heading select, .token-footer button'))
                .filter(element => {
                    const child = element.getBoundingClientRect();
                    return child.left < rect.left - 1 || child.right > rect.right + 1;
                }).map(element => element.getAttribute('aria-label') || element.textContent),
        };
    });
    expect(geometry.overflow).toBeLessThanOrEqual(1);
    expect(Math.abs(geometry.editorWidth - geometry.width)).toBeLessThanOrEqual(1);
    expect(geometry.outside).toEqual([]);
    await expect.poll(async () => {
        const geometry = await editorGeometry(page, 'date');
        return Math.abs(geometry.layoutWidth - geometry.width);
    }).toBeLessThanOrEqual(1);
}

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
});

test('the token list and single editor fill wide and narrow panes and support pointer and keyboard resizing', async ({page}) => {
    await populate(page, {
        date: {type: 'python', value: '# Today\nresult = datetime.today().strftime("%Y_%m_%d")'},
        a_long_name_that_must_fit_in_a_narrow_pane: {type: 'text', value: 'A fixed value'},
    });
    for (const width of [2200, 1440, 1000]) {
        await page.setViewportSize({width, height: 1100});
        await expectContained(page);
    }
    await page.setViewportSize({width: 1800, height: 1100});
    const separator = page.getByRole('separator', {name: 'Token list', exact: true});
    const oldWidth = (await editorGeometry(page, 'date')).width;
    const box = (await separator.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + 90, box.y + box.height / 2, {steps: 5});
    await page.mouse.up();
    await expect.poll(async () => (await editorGeometry(page, 'date')).width).toBeLessThan(oldWidth - 50);
    const dragged = (await editorGeometry(page, 'date')).width;
    await separator.focus();
    await page.keyboard.press('ArrowLeft');
    await expect.poll(async () => (await editorGeometry(page, 'date')).width).toBeGreaterThan(dragged + 10);
    await expectContained(page);
    const resized = (await page.locator('.token-sidebar').boundingBox())!.width;
    await page.getByRole('tab', {name: 'File templates', exact: true}).click();
    await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
    expect((await page.locator('.token-sidebar').boundingBox())!.width).toBeCloseTo(resized, 0);
});

test('the selected token uses the same editor surface as file templates in both appearances', async ({page}) => {
    await page.setViewportSize({width: 1800, height: 1100});
    await populate(page, {
        date: {type: 'python', value: '# Today\nresult = datetime.today().strftime("%Y_%m_%d")'},
        greeting: {type: 'text', value: 'Hello from MakeProject'},
    });
    for (const appearance of ['Dark', 'Light']) {
        await page.getByRole('button', {name: 'Settings', exact: true}).click();
        await page.getByRole('button', {name: appearance, exact: true}).click();
        await page.getByRole('button', {name: 'Done', exact: true}).click();
        const surface = await page.getByTestId('token-editor-date').locator('.monaco-editor-background').evaluate(element => getComputedStyle(element).backgroundColor);
        const margin = await page.getByTestId('token-editor-date').locator('.monaco-editor .margin').evaluate(element => getComputedStyle(element).backgroundColor);
        expect(margin).toBe(surface);
        await page.getByRole('tab', {name: 'File templates', exact: true}).click();
        const fileSurface = await page.locator('.file-editor .monaco-editor-background').evaluate(element => getComputedStyle(element).backgroundColor);
        expect(surface).toBe(fileSurface);
        await page.getByRole('tab', {name: 'Custom tokens', exact: true}).click();
        await page.getByRole('option', {name: 'greeting', exact: true}).click();
        await expect(page.getByTestId('token-editor-greeting').locator('.monaco-editor')).toBeVisible();
        expect(await page.getByTestId('token-editor-greeting').locator('.monaco-editor-background').evaluate(element => getComputedStyle(element).backgroundColor)).toBe(surface);
        await page.getByRole('option', {name: 'date', exact: true}).click();
        await page.screenshot({path: `_AI/patch-0.7.2/tokens-${appearance.toLowerCase()}.png`});
    }
});

test('one hundred tokens keep one full-height editor instead of mounting a scrolling form of editors', async ({page}) => {
    await populate(page, {
        date: {type: 'python', value: 'value = 40\nvalue + 2'},
        ...Object.fromEntries(Array.from({length: 99}, (_, i) => [`token_${String(i).padStart(3, '0')}`, {type: 'python' as const, value: Array.from({length: 100}, (_, line) => `value_${line} = ${line}`).join('\n')}])),
    });
    await expect(page.locator('.token-detail .monaco-editor')).toHaveCount(1);
    const short = await editorGeometry(page, 'date');
    const index = page.getByRole('listbox', {name: 'Custom tokens', exact: true});
    expect(await index.evaluate(element => element.scrollHeight > element.clientHeight)).toBe(true);
    await page.getByRole('option', {name: 'token_098', exact: true}).click();
    await expect(page.getByTestId('token-editor-token_098').locator('.monaco-editor')).toBeVisible();
    expect((await editorGeometry(page, 'token_098')).height).toBe(short.height);
    await expect(page.locator('.token-detail .monaco-editor')).toHaveCount(1);
    const dimensions = await page.locator('.token-detail').evaluate(detail => ({height: detail.clientHeight, editor: detail.querySelector('.token-single-editor')!.clientHeight}));
    expect(dimensions.height - dimensions.editor).toBeLessThan(80);
    expect(dimensions.editor).toBeGreaterThan(100);
});

test('the token index and long code scroll independently without overflowing the resource pane', async ({page}) => {
    await populate(page, {
        date: {type: 'python', value: Array.from({length: 100}, (_, i) => `value_${i} = "${'wide code '.repeat(25)}"`).join('\n')},
        ...Object.fromEntries(Array.from({length: 99}, (_, i) => [`extra_${i}`, {type: 'text' as const, value: `Value ${i}`}])) ,
    });
    const host = page.getByTestId('token-editor-date');
    const index = page.getByRole('listbox', {name: 'Custom tokens', exact: true});
    const box = (await host.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(500, 0);
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getScrollLeft(), editorKey('date'))).toBeGreaterThan(0);
    const before = await index.evaluate(element => element.scrollTop);
    await page.mouse.wheel(0, 200);
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getScrollTop(), editorKey('date'))).toBeGreaterThan(0);
    expect(await index.evaluate(element => element.scrollTop)).toBe(before);
    const editorScroll = await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getScrollTop(), editorKey('date'));
    const indexBox = (await index.boundingBox())!;
    await page.mouse.move(indexBox.x + indexBox.width / 2, indexBox.y + indexBox.height / 2);
    await page.mouse.wheel(0, 300);
    await expect.poll(() => index.evaluate(element => element.scrollTop)).toBeGreaterThan(before);
    expect(await page.evaluate(key => (window as any).__makeprojectEditors.get(key).getScrollTop(), editorKey('date'))).toBe(editorScroll);
    expect(await page.locator('.token-detail').evaluate(element => element.parentElement!.scrollWidth - element.parentElement!.clientWidth)).toBeLessThanOrEqual(1);
});
