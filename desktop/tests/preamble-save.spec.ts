import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';
import {settingsSection} from './settingsFixture';

const key = 'source/settings/preamble.py';
const preamble = ['def helper():', '    value = 4', '    return value', '',
    ...Array.from({length: 110}, (_, index) => `# Shared helper documentation ${index + 1}`)].join('\n');

test.beforeEach(async ({request}) => {await resetLibrary(request);});

async function openPreamble(page: Page, largeText = false) {
    if (largeText) {
        await page.addInitScript(() => localStorage.setItem('makeproject-lab:settings-size', JSON.stringify({width: 720, height: 640})));
    }
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await page.getByRole('button', {name: 'Settings', exact: true}).click();
    if (largeText) {
        const slider = page.getByRole('slider', {name: 'Interface text size', exact: true});
        await slider.focus();
        await page.keyboard.press('Home');
        for (let step = 0; step < 10; step++) await page.keyboard.press('ArrowRight');
    }
    await settingsSection(page, 'Python');
    await page.evaluate(({key, preamble}) => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.setValue(preamble);
        editor.setPosition({lineNumber: 2, column: 14});
        editor.focus();
    }, {key, preamble});
    // A single keystroke gives an unambiguous undo group across the save.
    await page.keyboard.type('2');
    await page.evaluate(async key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.pushUndoStop();
        editor.setPosition({lineNumber: 1, column: 1});
        await editor.getAction('editor.fold').run();
        editor.setPosition({lineNumber: 85, column: 9});
        editor.revealPositionInCenter({lineNumber: 85, column: 9});
    }, key);
    // Keep the editor visible before measuring. Focusing a clipped editor later
    // legitimately scrolls the Settings body and is unrelated to saving.
    await page.getByTestId('python-preamble-editor').scrollIntoViewIfNeeded();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getPending())).toBe(false);
    await page.evaluate(async () => {
        await (window as any).__MAKEPROJECT_LAB__.flushDraft();
        await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    });
}

async function holdSave(page: Page, fail = false) {
    let release!: () => void;
    const gate = new Promise<void>(resolve => {release = resolve;});
    let intercepted = false;
    await page.route('**/api/library', async route => {
        if (route.request().postDataJSON()?.action !== 'save' || intercepted) {await route.continue(); return;}
        intercepted = true;
        if (fail) {
            await gate;
            await route.fulfill({json: {version: 1, ok: false, error: {code: 'io_error', message: 'Save fixture: disk unavailable'}}});
        } else {
            const response = await route.fetch();
            await gate;
            await route.fulfill({response});
        }
    });
    return {release, started: () => intercepted};
}

async function observeEditor(page: Page) {
    return page.evaluateHandle(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        const model = editor.getModel();
        const node = editor.getDomNode();
        const viewport = document.querySelector('[data-testid="python-preamble-editor"]')!;
        const geometry = () => {
            const footer = document.querySelector('.settings-dialog .dialog-footer')!.getBoundingClientRect();
            return {height: viewport.getBoundingClientRect().height, top: viewport.getBoundingClientRect().top,
                footerHeight: footer.height, footerTop: footer.top};
        };
        const before = {position: editor.getPosition(), scroll: editor.getScrollTop(), view: editor.saveViewState(),
            ...geometry(), value: editor.getValue()};
        const modelChanges: unknown[] = [];
        const listener = editor.onDidChangeModel((event: unknown) => modelChanges.push(event));
        let themeMutations = 0;
        const observer = new MutationObserver(records => {
            for (const record of records) {
                const element = record.target instanceof Element ? record.target : record.target.parentElement;
                if (element?.closest('style.monaco-colors')) themeMutations++;
            }
        });
        observer.observe(document.head, {subtree: true, childList: true, characterData: true});
        return {
            sample: () => ({sameModel: editor.getModel() === model, sameNode: editor.getDomNode() === node,
                position: editor.getPosition(), scroll: editor.getScrollTop(), view: editor.saveViewState(),
                ...geometry(), value: editor.getValue(), modelChanges: modelChanges.length, themeMutations}),
            before,
            focus: () => editor.focus(),
            stop: () => {listener.dispose(); observer.disconnect();},
        };
    }, key);
}

for (const largeText of [false, true]) {
    test(`saving a preamble keeps its editor stable${largeText ? ' in a narrow dialog with larger text' : ''}`, async ({page}) => {
        await openPreamble(page, largeText);
        let previews = 0;
        page.on('request', request => {if (new URL(request.url()).pathname === '/api/preview') previews++;});
        const observed = await observeEditor(page);
        const before = await observed.evaluate(probe => probe.before);
        const folding = before.view.contributionsState['editor.contrib.folding'];
        expect(folding.collapsedRegions).toHaveLength(1);
        const save = await holdSave(page);
        let during;
        try {
            await page.getByRole('button', {name: 'Save changes', exact: true}).click();
            await expect.poll(save.started).toBe(true);
            await expect(page.getByRole('textbox', {name: 'Python interpreter', exact: true})).toBeDisabled();
            await observed.evaluate(probe => probe.focus());
            await page.keyboard.type('SHOULD_NOT_EDIT');
            during = await observed.evaluate(probe => probe.sample());
        } finally {save.release();}
        await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
        await expect(page.getByRole('textbox', {name: 'Python interpreter', exact: true})).toBeEnabled();
        const after = await observed.evaluate(probe => probe.sample());
        await observed.evaluate(probe => probe.stop());
        await test.info().attach('save-editor-state', {contentType: 'application/json', body: JSON.stringify({before, during, after}, null, 4)});
        for (const sample of [during!, after]) {
            expect.soft(sample.sameModel, 'Saving must not detach or substitute the Python model').toBe(true);
            expect.soft(sample.sameNode).toBe(true);
            expect.soft(sample.modelChanges).toBe(0);
            expect.soft(sample.themeMutations, 'Saving must not reinstall the global editor theme').toBe(0);
            expect.soft(sample.position).toEqual(before.position);
            expect.soft(sample.scroll).toBeCloseTo(before.scroll, 0);
            expect.soft(sample.height, 'Saving must not reflow the Settings editor').toBeCloseTo(before.height, 0);
            expect.soft(sample.top).toBeCloseTo(before.top, 0);
            expect.soft(sample.footerHeight).toBeCloseTo(before.footerHeight, 0);
            expect.soft(sample.footerTop).toBeCloseTo(before.footerTop, 0);
            expect.soft(sample.value).toBe(before.value);
            expect.soft(sample.view.contributionsState['editor.contrib.folding'].collapsedRegions).toEqual(folding.collapsedRegions);
        }
        expect(previews, 'Saving an already previewed value must not rerun Python').toBe(0);
        await page.evaluate(key => {
            const editor = (window as any).__makeprojectEditors.get(key);
            editor.focus();
            editor.trigger('test', 'undo', null);
        }, key);
        await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), key)).toBe(preamble);
        await observed.dispose();
    });
}

test('a failed preamble save preserves its model and undo history for retry', async ({page}) => {
    await openPreamble(page);
    const observed = await observeEditor(page);
    const before = await observed.evaluate(probe => probe.before);
    const save = await holdSave(page, true);
    try {
        await page.getByRole('button', {name: 'Save changes', exact: true}).click();
        await expect.poll(save.started).toBe(true);
    } finally {save.release();}
    await expect(page.locator('.library-error')).toContainText('Save fixture: disk unavailable');
    await expect(page.getByRole('button', {name: 'Save changes', exact: true})).toBeEnabled();
    const after = await observed.evaluate(probe => probe.sample());
    expect.soft(after.sameModel).toBe(true);
    expect.soft(after.modelChanges).toBe(0);
    expect(after.value).toBe(before.value);
    expect(after.position).toEqual(before.position);
    expect(after.scroll).toBeCloseTo(before.scroll, 0);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(true);
    await page.getByRole('button', {name: 'Save changes', exact: true}).click();
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getDirty())).toBe(false);
    expect(await observed.evaluate(probe => probe.sample().sameModel)).toBe(true);
    await observed.evaluate(probe => {probe.stop(); probe.focus();});
    await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.menuAction('undo'));
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), key)).toBe(preamble);
    await observed.dispose();
});
