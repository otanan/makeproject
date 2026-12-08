import {spawn} from 'node:child_process';
import {existsSync, readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {resolve} from 'node:path';

const root = fileURLToPath(new URL('..', import.meta.url));
const url = 'http://127.0.0.1:1420';
const version = JSON.parse(readFileSync(resolve(root, 'package.json'), 'utf8')).version;
const openBrowser = () => spawn('open', [url], {stdio: 'ignore'});
try {
    const response = await fetch(`${url}/api/health`, {signal: AbortSignal.timeout(800)});
    const data = await response.json();
    if (data.host === 'Browser preview') {
        if (data.version !== version) {
            console.error(`An older MakeProject preview is still running on port 1420. Close its Terminal window, then reopen this launcher for version ${version}.`);
            process.exit(1);
        }
        openBrowser();
        process.exit(0);
    }
} catch { /* Start this isolated demo when it is not already running. */ }

const vite = spawn(process.execPath, [resolve(root, 'node_modules/vite/bin/vite.js'), ...(existsSync(resolve(root, 'dist/index.html')) ? ['preview'] : []), '--host', '127.0.0.1'], {cwd: root, stdio: 'inherit'});
let stopping = false;
function stop(code = 0) {
    if (stopping) return;
    stopping = true;
    vite.kill('SIGTERM');
    setTimeout(() => process.exit(code), 500);
}
for (const child of [vite]) {
    child.on('error', error => {console.error(error.message); stop(1);});
    child.on('exit', code => {if (!stopping) stop(code || 0);});
}
process.on('SIGINT', () => stop());
process.on('SIGTERM', () => stop());
for (let attempt = 0; attempt < 100 && !stopping; attempt++) {
    try {
        const response = await fetch(`${url}/api/health`);
        if (response.ok) {
            console.log(`\nMakeProject: ${url}\nKeep this window open while using the browser preview. Press Control+C to stop.\n`);
            openBrowser();
            break;
        }
    } catch {}
    await new Promise(resolve => setTimeout(resolve, 100));
}
