import {invoke} from '@tauri-apps/api/core';
import {getCurrentWindow} from '@tauri-apps/api/window';
import type {editor} from 'monaco-editor/editor/editor.api';
import type {PreviewRequest, PreviewResult, Workspace} from './types';
import {runNativeMigrationSmoke} from './nativeMigrationSmoke';
import {runNativeDropSmoke} from './nativeDropSmoke';
import {inspectEditor} from './startupProfile';

interface Lab {
    getState(): {workspace: Workspace};
    getResult(): PreviewResult | null;
    getLibraryReady(): boolean;
    getDirty(): boolean;
    flushDraft(): Promise<void>;
    loadDemo(kind: string): void;
    restoreDemo(): void;
    resetSamples(): void;
}

const host = window as unknown as {
    __MAKEPROJECT_LAB__: Lab;
    __makeprojectEditors: Map<string, editor.IStandaloneCodeEditor>;
};
const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
async function until(predicate: () => unknown, description: string) {
    for (let i = 0; i < 200; i++) {
        if (predicate()) return;
        await delay(25);
    }
    throw new Error(`Timed out: ${description}`);
}

export async function runNativeSmoke(runtime: Record<string, unknown>) {
    if (runtime.native_migration_test) {
        const {runNativeFirstRunSmoke} = await import('./nativeFirstRunSmoke');
        await runNativeFirstRunSmoke(runtime);
        return;
    }
    const checks: {name: string; passed: boolean; detail?: unknown}[] = [];
    const measurements: Record<string, unknown> = {};
    const check = (name: string, passed: boolean, detail?: unknown) => {
        checks.push({name, passed, detail});
        if (!passed) throw new Error(name);
    };
    const request = (content: string, revision = 9000): PreviewRequest => ({
        revision,
        yaml: '- file: result.txt\n  template: example.txt\n',
        title: 'Native test', tokens: {}, files: {'example.txt': content},
    });
    try {
        await until(() => host.__MAKEPROJECT_LAB__?.getLibraryReady() && host.__MAKEPROJECT_LAB__?.getResult() && host.__makeprojectEditors?.size >= 2, 'workspace and editor startup');
        measurements.navigationToReadyMs = Math.round(performance.now());
        await until(() => inspectEditor('yaml-editor').positioned && inspectEditor('yaml-editor').syntaxColored, 'computed Monaco CSS and syntax colors');
        const rendering = inspectEditor('yaml-editor');
        measurements.editorRendering = rendering;
        check('Native Monaco lines and right-aligned gutter have valid computed positioning', rendering.positioned, rendering);
        check('Native Monaco syntax has multiple computed text colors', rendering.syntaxColored, rendering.colors);
        const source = [...host.__makeprojectEditors].find(([key]) => key.startsWith('source/files/'))![1];
        const original = source.getValue();
        source.executeEdits('native-close-check', [{range: {startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: 1}, text: '// Unsaved native close check\n'}]);
        await until(() => host.__MAKEPROJECT_LAB__.getDirty(), 'unsaved native edit');
        await getCurrentWindow().close();
        await until(() => document.querySelector('dialog[open] h2')?.textContent === 'Save changes before closing?', 'native close interception');
        const cancel = [...document.querySelectorAll<HTMLButtonElement>('dialog[open] button')].find(button => button.textContent === 'Cancel');
        cancel?.click();
        await until(() => !document.querySelector('dialog[open]'), 'cancel close');
        check('Native window close offers Save, Discard and Cancel without losing edits', source.getValue().startsWith('// Unsaved native close check'));
        source.setValue(original);
        await until(() => !host.__MAKEPROJECT_LAB__.getDirty(), 'restoring close fixture');
        await host.__MAKEPROJECT_LAB__.flushDraft();
        host.__MAKEPROJECT_LAB__.resetSamples();
        await delay(500);
        check('Runs in the actual WebKit app', /AppleWebKit/.test(navigator.userAgent) && !/Chrome\//.test(navigator.userAgent), navigator.userAgent);
        check('Sample project renders without errors', !host.__MAKEPROJECT_LAB__.getResult()?.error);
        check('Same guided tree component in all three panes', document.querySelectorAll('[role="tree"]').length === 3);
        check('All five panel dividers are keyboard accessible', document.querySelectorAll('[role="separator"][tabindex="0"]').length === 5);
        checks.push(...runNativeDropSmoke(runtime));

        const arithmetic = await invoke<PreviewResult>('preview', {request: request('Answer: {mp.py: 2 + 3}')});
        check('Inline Python executes inside a file template', arithmetic.tree[0]?.content === 'Answer: 5', arithmetic);
        const broken = await invoke<PreviewResult>('preview', {request: request('Header\n{mp.py: context["missing"]}')});
        check('Python errors carry the source template and line', broken.error?.template_name === 'example.txt' && broken.error.template_line === 2, broken.error);

        let heartbeats = 0;
        const heartbeat = setInterval(() => {heartbeats++;}, 16);
        const slowStarted = performance.now();
        const slow = invoke<PreviewResult>('preview', {request: request('{mp.py: (__import__("time").sleep(5), 8)[1]}', 9002)});
        await delay(120);
        const recovered = await invoke<PreviewResult>('preview', {request: request('{mp.py: 6 * 7}', 9003)});
        const superseded = await slow;
        measurements.cancelAndReplaceMs = Math.round(performance.now() - slowStarted);
        check('A newer edit cancels slow Python and renders the latest result', recovered.tree[0]?.content === '42' && !!superseded.error, {recovered, superseded});

        const timeoutStart = performance.now();
        const timedOut = await invoke<PreviewResult>('preview', {request: request('{mp.py: (__import__("time").sleep(5), 9)[1]}', 9004)});
        clearInterval(heartbeat);
        measurements.timeoutMs = Math.round(performance.now() - timeoutStart);
        measurements.uiHeartbeatsDuringSlowPython = heartbeats;
        measurements.documentFocusedDuringCheck = document.hasFocus();
        check('Runaway snippets stop at the two-second deadline', !!timedOut.error?.message.includes('exceeded 2 seconds') && performance.now() - timeoutStart < 3000, timedOut);
        check('WebKit timers continue while Python executes outside the UI', heartbeats > 0, heartbeats);

        host.__MAKEPROJECT_LAB__.loadDemo('large');
        await until(() => [...host.__makeprojectEditors].some(([name, editor]) => name.includes('large-file') && editor.getModel()?.getLineCount() === 10000), '10,000-line editor');
        await delay(300);
        const large = [...host.__makeprojectEditors].find(([name]) => name.includes('large-file'))![1];
        const samples: number[] = [];
        for (let i = 0; i < 25; i++) {
            const start = performance.now();
            large.executeEdits('native-smoke', [{range: {startLineNumber: 1, startColumn: 4, endLineNumber: 1, endColumn: 4}, text: 'x'}]);
            samples.push(performance.now() - start);
        }
        samples.sort((a, b) => a - b);
        measurements.largeDocument = {
            lines: 10000,
            samples: samples.length,
            medianModelEditMs: Number(samples[12].toFixed(2)),
            p95ModelEditMs: Number(samples[23].toFixed(2)),
            method: 'Synchronous programmatic Monaco model insertions, including content-change handlers; excludes painting and OS input latency. Animation frames are not a reliable automated metric when macOS occludes the window.',
        };
        check('Monaco edits a 10,000-line file in the native webview', large.getModel()?.getLineCount() === 10000);
        host.__MAKEPROJECT_LAB__.restoreDemo();
        await delay(500);
        host.__MAKEPROJECT_LAB__.loadDemo('folders');
        await until(() => document.querySelectorAll('[data-testid="file-tree"] [role="treeitem"]').length >= 1000, '1,000-file tree');
        const folder = document.querySelector<HTMLElement>('[data-testid="file-tree"] [data-path="_Benchmarks"]')!;
        // Searching expands matches. Clear it before measuring a real collapse.
        document.querySelector<HTMLButtonElement>('button[aria-label="Clear Search file templates"]')?.click();
        await until(() => document.querySelector<HTMLInputElement>('input[aria-label="Search file templates"]')?.value === '', 'clearing library search');
        await delay(50);
        if (folder.getAttribute('aria-expanded') === 'false') {
            folder.click();
            await delay(50);
        }
        folder.click();
        await delay(50);
        await until(() => folder.getAttribute('aria-expanded') === 'false', 'large folder collapse');
        check('A 1,000-file branch collapses in the shared tree', folder.getAttribute('aria-expanded') === 'false');
        host.__MAKEPROJECT_LAB__.restoreDemo();
        await delay(500);
        measurements.runtime = await invoke('runtime_info');
        const migration = await runNativeMigrationSmoke(runtime);
        checks.push(...migration.checks);
        measurements.migration = migration.artifacts;
    } catch (error) {
        checks.push({name: 'Native suite completed', passed: false, detail: String(error)});
        host.__MAKEPROJECT_LAB__?.restoreDemo();
    }
    host.__MAKEPROJECT_LAB__?.resetSamples();
    await delay(600); // Let the debounced draft save finish before the test runner closes the app.
    await invoke('write_test_report', {
        report: {runtime, checks, measurements, passed: checks.every(check => check.passed), userAgent: navigator.userAgent},
    });
}
