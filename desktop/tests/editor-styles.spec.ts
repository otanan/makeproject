import {readFileSync} from 'node:fs';
import {expect, test, type APIRequestContext, type Page} from '@playwright/test';
import {DEFAULT_SETTINGS, DEFAULT_STATE} from '../src/workspaceState';
import type {LibrarySnapshot} from '../src/serviceTypes';
import {resetLibrary} from './libraryFixture';

const config = JSON.parse(readFileSync(new URL('../src-tauri/tauri.conf.json', import.meta.url), 'utf8'));
const firstProject = '# First project\n- file: first.typ\n  template: first.typ\n';
const secondProject = '# Second project\n- file: second.typ\n  template: second.typ\n';
const workspace = {
    projects: {'First.yaml': firstProject, 'Second.yaml': secondProject},
    files: {
        'first.typ': '// First file\n#set text(size: 11pt)\n= First heading\nFirst body\n',
        'second.typ': '// Second file\n#set text(size: 12pt)\n= Second heading\nSecond body\n',
    },
    folders: [], projectFolders: [], binaryFiles: {},
};

async function call(request: APIRequestContext, action: string, payload: Record<string, unknown> = {}): Promise<LibrarySnapshot> {
    const health = await request.get('/api/health');
    expect((await health.json()).isolated_tests, 'Editor style tests require a disposable library').toBe(true);
    const response = await request.post('/api/library', {
        headers: {Origin: new URL(health.url()).origin},
        data: {version: 1, action, ...payload},
    });
    const result = await response.json();
    expect(response.ok()).toBe(true);
    expect(result.ok, result.error?.message).toBe(true);
    return result.data;
}

async function seed(request: APIRequestContext, appearance: 'light' | 'dark') {
    await resetLibrary(request);
    const loaded = await call(request, 'load');
    const saved = await call(request, 'save', {
        expectedRevision: loaded.revision, workspace, settings: DEFAULT_SETTINGS,
    });
    await call(request, 'session', {state: {
        version: 1, baseRevision: saved.revision, dirty: false,
        state: {...structuredClone(DEFAULT_STATE), workspace, appearance, settings: DEFAULT_SETTINGS,
            project: 'First.yaml', file: 'first.typ', title: '', tokens: {}, projectDetails: {}},
    }});
}

async function applyPackagedStylePolicy(page: Page) {
    // Vite preview does not send Tauri's CSP. Emulate the pinned Tauri asset
    // transformation: static <style> tags receive nonces, and those nonces are
    // appended to style-src. A nonce makes browsers ignore unsafe-inline, which
    // broke Monaco's dynamic theme sheets and initial line styles in 0.7.3.
    // Exercise the built entry and browser enforcement, not just a string check.
    await page.route(url => url.pathname === '/', async route => {
        const response = await route.fetch();
        const original = await response.text();
        expect(original, 'Run against the production Vite preview, not the dev server').toMatch(/<script[^>]+src=["']\/assets\//);
        const nonces: string[] = [];
        const body = original.replace(/<style\b([^>]*)>/gi, (tag, attributes: string) => {
            if (/\bnonce\s*=/i.test(attributes)) return tag;
            const nonce = `editor-style-regression-${nonces.length}`;
            nonces.push(`'nonce-${nonce}'`);
            return `<style${attributes} nonce="${nonce}">`;
        });
        const policy = (config.app.security.csp as string).split(';').map(directive => {
            const value = directive.trim();
            return value.startsWith('style-src ') && nonces.length ? `${value} ${nonces.join(' ')}` : value;
        }).join('; ');
        await route.fulfill({response, body, headers: {...response.headers(), 'content-security-policy': policy}});
    });
    await page.addInitScript(() => {
        const probe = {violations: [] as string[], overlaps: [] as string[], frames: 0};
        (window as any).__editorStyleProbe = probe;
        document.addEventListener('securitypolicyviolation', event => {
            if (event.effectiveDirective.startsWith('style-src')) {
                probe.violations.push(`${event.effectiveDirective}: ${event.blockedURI}`);
            }
        });
        const sample = () => {
            for (const host of document.querySelectorAll<HTMLElement>('.editor-host')) {
                if (!host.offsetHeight) continue;
                const lines = [...host.querySelectorAll<HTMLElement>('.view-lines > .view-line')];
                if (lines.length < 2) continue;
                const first = lines[0].getBoundingClientRect();
                const second = lines[1].getBoundingClientRect();
                if (!first.width || !first.height || !second.width || !second.height) continue;
                probe.frames++;
                if (second.top < first.bottom - 1 && probe.overlaps.length < 10) {
                    probe.overlaps.push(`${host.dataset.testid}: ${first.top}, ${second.top}, height ${first.height}`);
                }
            }
            requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
    });
}

async function expectRenderedEditors(page: Page, appearance: 'light' | 'dark', label: 'First' | 'Second') {
    const file = `${label.toLowerCase()}.typ`;
    const source = label === 'First' ? workspace.files['first.typ'] : workspace.files['second.typ'];
    // pending can still be false for the previous preview immediately after a
    // click. Inspect the expected models before checking their rendered output.
    for (const [key, value] of [
        [`source/projects/${label}.yaml`, label === 'First' ? firstProject : secondProject],
        [`source/files/${file}`, source],
        [`preview/output/${file}`, source],
    ]) {
        await expect.poll(() => page.evaluate(key => (window as any).__makeprojectEditors?.get(key)?.getValue(), key),
            {message: `${key} must contain the selected template's content`}).toBe(value);
    }
    await expect.poll(() => page.evaluate(() => {
        const sheets = [...document.querySelectorAll<HTMLStyleElement>('style.monaco-colors')];
        return sheets.length > 0 && sheets.every(style => (style.sheet?.cssRules.length || 0) > 0);
    }), {message: 'Monaco runtime theme styles must be accepted by the packaged CSP'}).toBe(true);

    const palette = appearance === 'dark'
        ? {comment: 'rgb(133, 137, 146)', keyword: 'rgb(197, 165, 214)'}
        : {comment: 'rgb(119, 123, 131)', keyword: 'rgb(135, 84, 160)'};
    for (const name of ['yaml-editor', 'file-editor', 'output-editor']) {
        const comment = name === 'yaml-editor' ? `# ${label} project` : `// ${label} file`;
        const keyword = name === 'yaml-editor' ? 'file' : '#set';
        await expect.poll(() => page.getByTestId(name).evaluate((host, {comment, keyword}) => {
            const lines = [...host.querySelectorAll<HTMLElement>('.view-lines > .view-line')];
            const spans = [...host.querySelectorAll<HTMLElement>('.view-line span')]
                .filter(span => !span.children.length && span.textContent?.trim());
            const color = (text: string) => {
                const span = spans.find(span => span.textContent?.replace(/\u00a0/g, ' ').trim() === text);
                return span ? getComputedStyle(span).color : null;
            };
            const gutter = host.querySelector<HTMLElement>('.margin-view-overlays .line-numbers');
            const first = lines[0]?.getBoundingClientRect();
            const second = lines[1]?.getBoundingClientRect();
            const number = gutter?.getBoundingClientRect();
            return {
                comment: color(comment),
                keyword: color(keyword),
                separated: !!first && !!second && first.height > 0 && second.height > 0
                    && second.top >= first.bottom - 1,
                gutter: !!number && !!first && number.width > 0
                    && number.left >= host.getBoundingClientRect().left && first.left >= number.right,
            };
        }, {comment, keyword}), {message: `${name} must have ${appearance} syntax colors, distinct lines, and an aligned gutter`})
            .toEqual({...palette, separated: true, gutter: true});
    }
}

for (const appearance of ['light', 'dark'] as const) {
    test(`packaged CSP preserves editor rendering on startup and template switches in ${appearance} mode`, async ({page, request}) => {
        await seed(request, appearance);
        await applyPackagedStylePolicy(page);
        await page.goto('/');
        await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
        await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getPending())).toBe(false);
        await expectRenderedEditors(page, appearance, 'First');

        for (const label of ['Second', 'First', 'Second', 'First'] as const) {
            await page.getByRole('tree', {name: 'Project templates', exact: true})
                .getByRole('treeitem', {name: label, exact: true}).click();
            await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().project)).toBe(`${label}.yaml`);
            await page.getByRole('tree', {name: 'File templates', exact: true})
                .getByRole('treeitem', {name: `${label.toLowerCase()}.typ`, exact: true}).click();
            await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getPending())).toBe(false);
            await expectRenderedEditors(page, appearance, label);
        }

        const probe = await page.evaluate(() => (window as any).__editorStyleProbe);
        expect(probe.frames).toBeGreaterThan(0);
        expect(probe.overlaps, 'Editor lines must never overlap on a rendered frame').toEqual([]);
        expect(probe.violations, 'The packaged policy must accept Monaco styling').toEqual([]);
        await page.screenshot({path: test.info().outputPath(`editors-${appearance}.png`)});
    });
}
