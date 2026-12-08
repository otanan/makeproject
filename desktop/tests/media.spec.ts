import {expect, test, type Locator, type Page} from '@playwright/test';
import {gzipSync} from 'node:zlib';
import {resetLibrary} from './libraryFixture';

const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400"><rect width="800" height="400" fill="#358378"/><circle cx="400" cy="200" r="100" fill="white"/></svg>';
const tinyPng = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==';

function twoPagePdf() {
    const stream = (text: string) => `<< /Length ${Buffer.byteLength(text)} >>\nstream\n${text}endstream`;
    const objects = [
        '<< /Type /Catalog /Pages 2 0 R >>',
        '<< /Type /Pages /Count 2 /Kids [3 0 R 5 0 R] >>',
        '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Contents 4 0 R >>',
        stream('0.2 0.5 0.4 rg 0 0 100 150 re f\n'),
        '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 6 0 R >>',
        stream('0.5 0.2 0.4 rg 0 0 150 100 re f\n'),
    ];
    let document = '%PDF-1.4\n';
    const offsets = [0];
    objects.forEach((object, index) => {offsets.push(Buffer.byteLength(document)); document += `${index + 1} 0 obj\n${object}\nendobj\n`;});
    const xref = Buffer.byteLength(document);
    document += `xref\n0 ${offsets.length}\n0000000000 65535 f \n`;
    document += offsets.slice(1).map(offset => `${String(offset).padStart(10, '0')} 00000 n \n`).join('');
    document += `trailer\n<< /Size ${offsets.length} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
    return Buffer.from(document).toString('base64');
}

async function selectFile(page: Page, path: string) {
    await page.getByRole('tree', {name: 'File templates', exact: true}).locator(`[data-path="${path}"]`).click();
    return page.locator('.file-editor').getByTestId('media-preview');
}
async function loaded(view: Locator) {
    await expect(view.getByTestId('media-image')).toBeVisible();
    await expect(view.locator('.media-loading')).toHaveCount(0);
    await expect(view.getByRole('button', {name: 'Zoom in', exact: true})).toBeEnabled();
}
async function addFiles(page: Page, files: Record<string, string>, binaryFiles: Record<string, string> = {}, yaml?: string) {
    await page.evaluate(({files, binaryFiles, yaml}) => {
        const api = (window as any).__MAKEPROJECT_LAB__;
        const workspace = api.getState().workspace;
        Object.assign(workspace.files, files);
        workspace.binaryFiles = {...workspace.binaryFiles, ...binaryFiles};
        if (yaml) workspace.projects['Typst/Presentation.yaml'] = yaml;
        api.setWorkspace(workspace);
    }, {files, binaryFiles, yaml});
}

test.beforeEach(async ({page, request}) => {
    await resetLibrary(request);
    await page.goto('/');
    await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__?.getLibraryReady())).toBe(true);
});

test('SVG Fit, zoom, pan and resizing keep the source editable and unchanged', async ({page}) => {
    await addFiles(page, {'diagram.svg': svg});
    const view = await selectFile(page, 'diagram.svg');
    await loaded(view);
    const fit = view.getByRole('button', {name: 'Fit preview to pane'});
    await expect(fit).toHaveAttribute('aria-pressed', 'true');
    const initialZoom = await view.getByLabel('Preview zoom').textContent();
    for (let index = 0; index < 4; index++) await view.getByRole('button', {name: 'Zoom in', exact: true}).click();
    await expect(fit).toHaveAttribute('aria-pressed', 'false');
    await expect(view.getByLabel('Preview zoom')).not.toHaveText(initialZoom!);
    const canvas = view.getByTestId('media-viewport');
    const box = (await canvas.boundingBox())!;
    await canvas.evaluate(element => {element.scrollLeft = 40; element.scrollTop = 40;});
    const scrollBefore = await canvas.evaluate(element => element.scrollLeft);
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 - 35, box.y + box.height / 2 - 20, {steps: 4});
    await page.mouse.up();
    expect(await canvas.evaluate(element => element.scrollLeft)).toBeGreaterThan(scrollBefore);
    await fit.click();
    await page.setViewportSize({width: 1100, height: 800});
    await expect.poll(async () => {
        const image = (await view.getByTestId('media-image').boundingBox())!;
        const viewport = (await canvas.boundingBox())!;
        return image.width <= viewport.width && image.height <= viewport.height;
    }).toBe(true);
    await page.screenshot({path: '_AI/migration-06/media-svg-fit.png'});
    await page.getByRole('button', {name: 'Edit SVG', exact: true}).click();
    await expect.poll(() => page.evaluate(() => (window as any).__makeprojectEditors.get('source/files/diagram.svg')?.getValue())).toBe(svg);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.files['diagram.svg'])).toBe(svg);
});

test('PDF page controls work independently in source and generated previews', async ({page}) => {
    const original = twoPagePdf();
    await addFiles(page, {}, {'pages.pdf': original}, '- file: rendered.pdf\n  template: pages.pdf\n');
    const source = await selectFile(page, 'pages.pdf');
    const output = page.locator('.output-pane').getByTestId('media-preview');
    await loaded(source);
    await loaded(output);
    await expect(source.getByRole('spinbutton', {name: 'PDF page'})).toHaveValue('1');
    await expect(source.locator('.media-page-count')).toHaveText('of 2');
    const first = await source.getByTestId('media-image').getAttribute('src');
    await source.getByRole('button', {name: 'Next page', exact: true}).click();
    await loaded(source);
    await expect(source.getByRole('spinbutton', {name: 'PDF page'})).toHaveValue('2');
    await expect(source.getByRole('button', {name: 'Next page', exact: true})).toBeDisabled();
    await expect.poll(async () => await source.getByTestId('media-image').getAttribute('src') !== first).toBe(true);
    await expect(output.getByRole('spinbutton', {name: 'PDF page'})).toHaveValue('1');
    await page.screenshot({path: '_AI/migration-06/media-pdf-pages.png'});
    await output.getByRole('spinbutton', {name: 'PDF page'}).fill('2');
    await output.getByRole('spinbutton', {name: 'PDF page'}).press('Enter');
    await loaded(output);
    await expect(output.getByRole('spinbutton', {name: 'PDF page'})).toHaveValue('2');
    await source.getByRole('button', {name: 'Previous page', exact: true}).click();
    await loaded(source);
    await expect(source.getByRole('spinbutton', {name: 'PDF page'})).toHaveValue('1');
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.binaryFiles['pages.pdf'])).toBe(original);
});

test('PDF page input clamps invalid values without losing the current preview', async ({page}) => {
    await addFiles(page, {}, {'pages.pdf': twoPagePdf()});
    const view = await selectFile(page, 'pages.pdf');
    await loaded(view);
    const number = view.getByRole('spinbutton', {name: 'PDF page'});
    await number.fill('99');
    await number.press('Enter');
    await loaded(view);
    await expect(number).toHaveValue('2');
    await number.fill('0');
    await number.press('Enter');
    await loaded(view);
    await expect(number).toHaveValue('1');
    await expect(view.getByRole('alert')).toHaveCount(0);
});

test('compressed SVG previews locally and broken or unsupported assets retain clear messages', async ({page}) => {
    const compressed = gzipSync(Buffer.from(svg)).toString('base64');
    await addFiles(page, {}, {'diagram.svgz': compressed, 'broken.pdf': Buffer.from('not a PDF').toString('base64'), 'archive.zip': Buffer.from([0, 255, 1]).toString('base64')});
    const image = await selectFile(page, 'diagram.svgz');
    await loaded(image);
    await expect(image.getByTestId('media-image')).toHaveAttribute('src', /^data:image\/svg\+xml;base64,/);
    const broken = await selectFile(page, 'broken.pdf');
    await expect(broken.getByRole('alert')).toContainText('could not be displayed');
    await expect(broken.getByRole('button', {name: 'Retry preview'})).toBeVisible();
    const unsupported = await selectFile(page, 'archive.zip');
    await expect(unsupported).toContainText('copied unchanged');
    await expect(unsupported.getByRole('toolbar')).toHaveCount(0);
    expect(await page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getState().workspace.binaryFiles['diagram.svgz'])).toBe(compressed);
});

test('switching files ignores an older media response without flashing its image or error', async ({page}) => {
    let release: (() => void) | undefined;
    const held = new Promise<void>(resolve => {release = resolve;});
    let finish: (() => void) | undefined;
    const completed = new Promise<void>(resolve => {finish = resolve;});
    let started = false;
    await page.route('**/api/library', async route => {
        const body = route.request().postDataJSON();
        if (body.action !== 'media_preview' || body.name !== 'slow.pdf') return route.continue();
        started = true;
        await held;
        await route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify({ok: true, data: {kind: 'pdf', page: 1, pageCount: 1, width: 100, height: 200, dataUrl: `data:image/png;base64,${tinyPng}`}})});
        finish!();
    });
    try {
        await addFiles(page, {'diagram.svg': svg}, {'slow.pdf': twoPagePdf()});
        await selectFile(page, 'slow.pdf');
        await expect.poll(() => started).toBe(true);
        const current = await selectFile(page, 'diagram.svg');
        await loaded(current);
        release!();
        await completed;
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        await expect.poll(() => page.evaluate(() => (window as any).__MAKEPROJECT_LAB__.getPending())).toBe(false);
        await expect(current.getByTestId('media-image')).toHaveAttribute('alt', 'diagram.svg');
        await expect(current.getByTestId('media-image')).toHaveAttribute('src', /^data:image\/svg\+xml/);
        await expect(current.getByRole('spinbutton', {name: 'PDF page'})).toHaveCount(0);
        await expect(current.getByRole('alert')).toHaveCount(0);
    } finally {release!();}
});
