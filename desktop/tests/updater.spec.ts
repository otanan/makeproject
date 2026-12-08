import {test, expect, type Page} from '@playwright/test';
import {createServer, type Server} from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve, extname, sep} from 'node:path';
import {execFileSync} from 'node:child_process';

// A separate static component bundle/server; never resets the library service,
// impersonates native IPC, or enables a fixture inside the production app.
let server: Server;
let base: string;
const root = resolve(import.meta.dirname, '..');
const output = resolve(root, '_AI/updater-ui-fixture');
test.beforeAll(async () => {
    execFileSync(process.execPath, [resolve(root, 'node_modules/vite/bin/vite.js'), 'build', '--config', 'tests/updaterFixture.config.ts'], {cwd: root, stdio: 'pipe'});
    server = createServer(async (request, response) => {
        try {
            const path = resolve(output, '.' + decodeURIComponent(new URL(request.url || '/', 'http://localhost').pathname));
            if (path !== output && !path.startsWith(output + sep)) {response.writeHead(403); response.end(); return;}
            const target = path === output ? resolve(output, 'index.html') : path;
            const bytes = await readFile(target);
            response.setHeader('Content-Type', ({'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css'} as Record<string, string>)[extname(target)] || 'application/octet-stream');
            response.end(bytes);
        } catch {response.writeHead(404); response.end();}
    });
    await new Promise<void>(accept => server.listen(0, '127.0.0.1', accept));
    base = `http://127.0.0.1:${(server.address() as {port: number}).port}`;
});
test.afterAll(async () => {if (server) await new Promise<void>((accept, reject) => server.close(error => error ? reject(error) : accept()));});

async function fixture(page: Page, query = '') {
    await page.goto(base + '/' + query);
    await expect(page.getByRole('region', {name: 'Application updates'})).toBeVisible();
}
async function emit(page: Page, patch: Record<string, unknown>) {await page.evaluate(value => (window as any).updaterFixture.emit(value), patch);}
async function resolveRequest(page: Page, name: string, patch: Record<string, unknown>, late = false) {
    await page.evaluate(({name, patch, late}) => (window as any).updaterFixture.resolve(name, patch, late), {name, patch, late});
}
const release = {phase: 'available', version: '3.1.0', publishedAt: '2026-12-03T12:00:00Z', notes: 'Faster navigation\n\n<img src=x onerror=alert(1)>'};

test('unconfigured builds are explicit and have no misleading check or install action', async ({page}) => {
    await fixture(page, '?phase=unconfigured');
    await expect(page.getByText('Updates are not configured', {exact: true})).toBeVisible();
    await expect(page.getByRole('button')).toHaveCount(0);
    await expect(page.getByText('Installed 3.0.0')).toBeVisible();
});

test('check, release notes, progress and verified installation follow the state machine', async ({page}) => {
    await fixture(page);
    await page.getByRole('button', {name: 'Check again'}).click();
    await expect(page.getByRole('heading', {name: 'Checking for updates…'})).toBeVisible();
    await resolveRequest(page, 'check', release);
    await expect(page.getByRole('heading', {name: 'Version 3.1.0'})).toBeVisible();
    await expect(page.locator('time')).toHaveText('2026-12-03');
    await expect(page.getByLabel('New release notes')).toContainText('<img src=x onerror=alert(1)>');
    await expect(page.getByLabel('New release notes').locator('img')).toHaveCount(0);
    await page.getByRole('button', {name: 'Download update'}).click();
    await emit(page, {downloadedBytes: 1048576, totalBytes: 2097152});
    await expect(page.getByRole('progressbar')).toHaveAttribute('value', '0.5');
    await expect(page.getByText('1.0 MB of 2.0 MB')).toBeVisible();
    await resolveRequest(page, 'download', {phase: 'ready', message: 'Download verified.'});
    await page.getByRole('button', {name: 'Install and restart…'}).click();
    expect(await page.evaluate(() => (window as any).updaterFixture.calls)).toEqual(['check', 'download', 'install']);
});

test('unknown download length, cancel and late completion do not flash a stale ready state', async ({page}) => {
    await fixture(page);
    await emit(page, release);
    await page.getByRole('button', {name: 'Download update'}).click();
    await expect(page.getByRole('progressbar')).not.toHaveAttribute('value');
    await page.getByRole('button', {name: 'Cancel', exact: true}).click();
    await expect(page.getByRole('button', {name: 'Download update'})).toBeEnabled();
    await resolveRequest(page, 'download', {phase: 'ready'}, true);
    await expect(page.getByRole('button', {name: 'Install and restart…'})).toHaveCount(0);
    await expect(page.getByRole('alert')).toHaveCount(0);
});

test('automatic check and network failure allow an explicit retry and current state', async ({page}) => {
    await fixture(page, '?autoCheck');
    await expect(page.getByRole('heading', {name: 'Checking for updates…'})).toBeVisible();
    await page.evaluate(() => (window as any).updaterFixture.reject('check', 'Network unavailable'));
    await expect(page.getByRole('alert')).toContainText('Network unavailable');
    await page.getByRole('button', {name: 'Check again'}).click();
    await resolveRequest(page, 'check', {phase: 'current'});
    await expect(page.getByRole('heading', {name: 'MakeProject is up to date'})).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);
});

test('blocked installation explains why and never invokes the parent callback', async ({page}) => {
    await fixture(page, '?blocked=Finish%20the%20output%20job.');
    await emit(page, {...release, phase: 'ready'});
    await expect(page.getByRole('button', {name: 'Install and restart…'})).toBeDisabled();
    await expect(page.getByText('Finish the output job.')).toBeVisible();
    expect(await page.evaluate(() => (window as any).updaterFixture.calls)).toEqual([]);
});

test('save failure remains actionable; installing and restarting expose no destructive controls', async ({page}) => {
    await fixture(page, '?failInstall');
    await emit(page, {...release, phase: 'ready'});
    await page.getByRole('button', {name: 'Install and restart…'}).click();
    await expect(page.getByRole('alert')).toContainText('Could not save the last edit');
    await expect(page.getByRole('button', {name: 'Install and restart…'})).toBeEnabled();
    for (const phase of ['installing', 'restarting']) {
        await emit(page, {phase, backupPath: '/temporary/MakeProject-3.0.0.app'});
        await expect(page.getByRole('button')).toHaveCount(0);
        await expect(page.getByText('Previous app retained at')).toBeVisible();
    }
});
