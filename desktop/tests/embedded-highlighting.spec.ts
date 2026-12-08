import {expect, test, type Page} from '@playwright/test';
import {resetLibrary} from './libraryFixture';

const key = 'source/projects/Typst/Presentation.yaml';
const keyword = 'rgb(197, 165, 214)';
const comment = 'rgb(133, 137, 146)';
const template = 'rgb(133, 188, 177)';
const plain = 'rgb(225, 226, 229)';

async function show(page: Page, source: string) {
    await page.evaluate(({key, source}) => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.setValue(source);
        editor.setPosition({lineNumber: 1, column: 1});
        editor.revealLine(1);
        editor.focus();
    }, {key, source});
}

async function color(page: Page, text: string, occurrence = 0) {
    return page.evaluate(({key, text, occurrence}) => {
        const editor = (window as any).__makeprojectEditors.get(key);
        // Inspect visible output rather than Monaco's private tokenization APIs.
        const spans = Array.from(editor.getDomNode().querySelectorAll('.view-line span')) as HTMLElement[];
        const leaf = spans.filter(span => span.children.length === 0 && span.textContent?.replace(/\u00a0/g, ' ').includes(text))[occurrence];
        return leaf ? getComputedStyle(leaf).color : null;
    }, {key, text, occurrence});
}

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
    await expect.poll(() => page.evaluate(key => Boolean((window as any).__makeprojectEditors?.has(key)), key)).toBe(true);
});

test('literal Typst content uses native embedded highlighting and retains MakeProject tokens', async ({page}) => {
    await show(page, [
        '- file: "{mp:title}.typ"',
        '  content: |',
        '    #import "preamble/cover-letter.typ": *',
        '',
        '    #show: cover-letter.with(',
        '        title: [{mp:title}],',
        '    )',
        '    // approve changes',
        '  template: something.typ',
    ].join('\n'));
    await expect.poll(() => color(page, '#import')).toBe(keyword);
    await expect.poll(() => color(page, '#show')).toBe(keyword);
    await expect.poll(() => color(page, '// approve')).toBe(comment);
    // Bracket pair colorization intentionally separates the token's braces.
    await expect.poll(() => color(page, 'mp:title', 1)).toBe(template);
    await expect.poll(() => color(page, 'template')).toBe(keyword);
    await page.screenshot({path: '_AI/patch-0.7.1/inline-typst.png'});
});

test('nested folders, blank lines and sibling files keep their own language scope', async ({page}) => {
    await show(page, [
        '- folder: nested',
        '  contents:',
        "    - file: 'first.TYP'",
        '      content: |-',
        '        #set page(width: 10cm)',
        '        /* continuing',
        '',
        '          comment */',
        '    - file: script.py',
        '      content: |',
        '        # Python comment',
        '        return True',
        '- file: letter.tex',
        '  content: |',
        '    \\documentclass{article}',
        '    % Latex comment',
    ].join('\n'));
    await expect.poll(() => color(page, '#set')).toBe(keyword);
    await expect.poll(() => color(page, 'comment */')).toBe(comment);
    await expect.poll(() => color(page, '# Python')).toBe(comment);
    await expect.poll(() => color(page, 'return')).toBe(keyword);
    await expect.poll(() => color(page, '\\documentclass')).toBe(keyword);
    await expect.poll(() => color(page, '% Latex')).toBe(comment);
});

test('unknown files, unrelated scalars and content before filename stay plain', async ({page}) => {
    await show(page, [
        '- file: unknown.xyz',
        '  content: |',
        '    # unknown syntax',
        '- file: known.typ',
        '  description: |',
        '    # documentation text',
        '    - file: fake.typ',
        '      content: |',
        '        # literal example',
        '  content: |',
        '    #set page()',
        '- content: |',
        '    # filename follows',
        '  file: later.typ',
    ].join('\n'));
    for (const text of ['# unknown', '# documentation', '# literal', '# filename']) {
        await expect.poll(() => color(page, text)).toBe(plain);
    }
    await expect.poll(() => color(page, '#set')).toBe(keyword);
});

test('explicit scalar indentation permits deeper code followed by a dedent within the block', async ({page}) => {
    await show(page, [
        '- file: example.typ',
        '  content: |2-',
        '      #set page()',
        '    #show: document',
        '  template: other.typ',
    ].join('\n'));
    await expect.poll(() => color(page, '#set')).toBe(keyword);
    await expect.poll(() => color(page, '#show')).toBe(keyword);
    await expect.poll(() => color(page, 'template')).toBe(keyword);
});

test('an empty list scalar ends before a sibling mapping key', async ({page}) => {
    await show(page, [
        '- description: |',
        '',
        '  file: example.typ',
        '  content: |',
        '    #set page()',
        '- file: unknown.xyz',
        '  content: |2',
        '      # deeper plain content',
        '    # still plain content',
        '  template: other.xyz',
    ].join('\n'));
    await expect.poll(() => color(page, 'file')).toBe(keyword);
    await expect.poll(() => color(page, '#set')).toBe(keyword);
    await expect.poll(() => color(page, '# deeper')).toBe(plain);
    await expect.poll(() => color(page, '# still')).toBe(plain);
    await expect.poll(() => color(page, 'template')).toBe(keyword);
});

test('editing the filename retokenizes content while undo and embedded token completion remain usable', async ({page}) => {
    await show(page, '- file: example.typ\n  content: |\n    #set page()');
    await expect.poll(() => color(page, '#set')).toBe(keyword);
    await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.setSelection({startLineNumber: 1, startColumn: 17, endLineNumber: 1, endColumn: 20});
        editor.focus();
    }, key);
    await page.keyboard.insertText('py');
    await expect.poll(() => color(page, '#set')).toBe(comment);
    await page.keyboard.press('Meta+z');
    await expect.poll(() => color(page, '#set')).toBe(keyword);

    await show(page, '- file: example.typ\n  content: |\n    {mp:ti');
    await page.evaluate(key => {
        const editor = (window as any).__makeprojectEditors.get(key);
        editor.setPosition({lineNumber: 3, column: editor.getModel().getLineMaxColumn(3)});
    }, key);
    await page.keyboard.press('Control+Space');
    const popup = page.locator('.suggest-widget.visible');
    await expect(popup).toBeVisible();
    await expect(popup).toContainText('title');
    await page.keyboard.press('Enter');
    await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors.get(key).getValue(), key)).toContain('{mp:title}');
});
