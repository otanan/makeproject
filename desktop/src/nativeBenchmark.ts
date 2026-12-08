import {invoke} from '@tauri-apps/api/core';
import type {editor} from 'monaco-editor/editor/editor.api';
import type {PreviewResult, Workspace} from './types';

interface BenchmarkState {
    workspace: Workspace;
    project: string;
    file: string;
    title: string;
    workloads?: {
        large: {path: string; content: string};
        folders: {files: Record<string, string>; folders: string[]};
    };
    [key: string]: unknown;
}

interface Lab {
    getState(): BenchmarkState;
    getResult(): PreviewResult | null;
    getPending(): boolean;
    getLibraryReady(): boolean;
    requestClose(): void;
    restoreState(state: BenchmarkState): void;
}

interface Command {
    seq: number;
    action: string;
    name?: 'baseline' | 'large' | 'folders';
    folder?: string;
    count?: number;
    intervalMs?: number;
}

const host = window as unknown as {
    __MAKEPROJECT_LAB__: Lab;
    __makeprojectEditors: Map<string, editor.IStandaloneCodeEditor>;
};
const delay = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));
const emit = (event: Record<string, unknown>) => invoke('benchmark_emit', {event});

async function until(predicate: () => unknown, description: string, timeout = 15000) {
    const deadline = performance.now() + timeout;
    while (!predicate()) {
        if (performance.now() >= deadline) throw new Error(`Timed out: ${description}`);
        await delay(10);
    }
}

function twoFrames(): Promise<void> {
    return new Promise((resolve, reject) => {
        let frame = 0;
        const timer = setTimeout(() => {
            cancelAnimationFrame(frame);
            reject(new Error('No foreground animation frames within 2 seconds; activate the app before UI timing.'));
        }, 2000);
        frame = requestAnimationFrame(() => {
            frame = requestAnimationFrame(() => {
                clearTimeout(timer);
                resolve();
            });
        });
    });
}

function distribution(samples: number[]) {
    const sorted = [...samples].sort((a, b) => a - b);
    return {
        samples,
        median: sorted[Math.floor(sorted.length / 2)],
        p95: sorted[Math.ceil(sorted.length * .95) - 1],
        min: sorted[0],
        max: sorted.at(-1),
    };
}

function fileRow(path: string): HTMLElement | undefined {
    return [...document.querySelectorAll<HTMLElement>('[data-testid="file-tree"] [data-path]')]
        .find(element => element.dataset.path === path);
}

function inspect() {
    const rect = (selector: string) => {
        const element = document.querySelector(selector);
        if (!element) return null;
        const bounds = element.getBoundingClientRect();
        return {x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height};
    };
    const toolbar = document.querySelector<HTMLElement>('.toolbar')!;
    return {
        viewport: {width: innerWidth, height: innerHeight, devicePixelRatio},
        documentFocused: document.hasFocus(),
        visibility: document.visibilityState,
        theme: document.documentElement.dataset.theme,
        toolbar: {...rect('.toolbar'), paddingLeft: getComputedStyle(toolbar).paddingLeft, dragRegion: toolbar.dataset.tauriDragRegion},
        sidebar: rect('.project-sidebar'),
        editors: [...host.__makeprojectEditors].map(([path, instance]) => ({path, lines: instance.getModel()?.getLineCount()})),
        fileTreeRows: document.querySelectorAll('[data-testid="file-tree"] [role="treeitem"]').length,
        previewResult: host.__MAKEPROJECT_LAB__.getResult(),
    };
}

export async function runNativeBenchmark(runtime: Record<string, unknown>) {
    if (!runtime.benchmark) throw new Error('Native benchmarks require an isolated benchmark launch.');
    try {
        await invoke('benchmark_visibility', {visible: true});
        const fixture = runtime.benchmark_state as BenchmarkState | undefined;
        if (!fixture?.workloads) throw new Error('Benchmark fixture must include workloads.');
        const expectedDescription = fixture.workspace.projects[fixture.project].match(/^#\s*description:\s*(.+)$/m)?.[1];
        await until(() => {
            const lab = host.__MAKEPROJECT_LAB__;
            if (!lab?.getLibraryReady()) return false;
            const state = lab.getState();
            return state.project === fixture.project && state.file === fixture.file && state.title === fixture.title
                && JSON.stringify(state.workspace) === JSON.stringify(fixture.workspace);
        }, 'the requested benchmark fixture to replace the initial workspace');
        await until(() => host.__MAKEPROJECT_LAB__.getResult()
            && (!expectedDescription || host.__MAKEPROJECT_LAB__.getResult()?.description === expectedDescription)
            && !host.__MAKEPROJECT_LAB__.getPending()
            && host.__makeprojectEditors?.has(`source/files/${fixture.file}`)
            && [...host.__makeprojectEditors.keys()].some(path => path.startsWith('preview/')),
        'fixture editors and its completed preview');
        if (host.__MAKEPROJECT_LAB__.getResult()?.error) throw new Error(JSON.stringify(host.__MAKEPROJECT_LAB__.getResult()?.error));
        const baseline = structuredClone(host.__MAKEPROJECT_LAB__.getState());
        const workloads = fixture.workloads;
        await twoFrames();
        const {benchmark_state: _fixture, ...runtimeInfo} = runtime;
        await emit({event: 'ready', runtime: runtimeInfo, ...inspect()});

        while (true) {
            const command = await invoke<Command | null>('benchmark_receive');
            if (!command) break;
            try {
                if (command.action === 'quit') {
                    // The entire driver is opt-in and runs on a disposable Lab
                    // library. Still use the normal guarded shutdown path so
                    // worker cleanup is measured rather than a forced kill.
                    await emit({event: 'result', seq: command.seq, action: 'quit', ok: true});
                    host.__MAKEPROJECT_LAB__.requestClose();
                    return;
                }
                const count = Math.max(1, Math.min(100, command.count ?? 30));
                let detail: Record<string, unknown>;
                if (command.action === 'workload') {
                    const next = structuredClone(baseline);
                    if (command.name === 'large') {
                        const sample = workloads.large;
                        next.workspace.files[sample.path] = sample.content;
                        next.file = sample.path;
                    } else if (command.name === 'folders') {
                        const sample = workloads.folders;
                        Object.assign(next.workspace.files, sample.files);
                        next.workspace.folders = [...new Set([...next.workspace.folders, ...sample.folders])];
                    } else if (command.name !== 'baseline') throw new Error(`Unknown workload: ${command.name}`);
                    const previous = host.__MAKEPROJECT_LAB__.getResult();
                    const start = performance.now();
                    host.__MAKEPROJECT_LAB__.restoreState(next);
                    await until(() => host.__MAKEPROJECT_LAB__.getResult() !== previous && !host.__MAKEPROJECT_LAB__.getPending(), 'new workload preview');
                    if (host.__MAKEPROJECT_LAB__.getResult()?.error) throw new Error(JSON.stringify(host.__MAKEPROJECT_LAB__.getResult()?.error));
                    await twoFrames();
                    detail = {name: command.name, loadMs: performance.now() - start, ...inspect()};
                } else if (command.action === 'treeToggle') {
                    if (!command.folder) throw new Error('treeToggle requires a folder path.');
                    const parts = command.folder.split('/');
                    for (let i = 1; i < parts.length; i++) {
                        const ancestor = fileRow(parts.slice(0, i).join('/'));
                        if (ancestor?.getAttribute('aria-expanded') === 'false') {ancestor.click(); await twoFrames();}
                    }
                    const row = fileRow(command.folder);
                    if (!row?.hasAttribute('aria-expanded')) throw new Error(`Folder is not visible: ${command.folder}`);
                    row.scrollIntoView({block: 'nearest'});
                    await twoFrames();
                    const dispatch: number[] = [];
                    const commit: number[] = [];
                    for (let i = 0; i < count; i++) {
                        const before = row.getAttribute('aria-expanded');
                        const start = performance.now();
                        row.click();
                        dispatch.push(performance.now() - start);
                        await twoFrames();
                        commit.push(performance.now() - start);
                        if (row.getAttribute('aria-expanded') === before) throw new Error('Folder toggle did not commit.');
                        await delay(Math.max(0, 40 - (performance.now() - start)));
                    }
                    detail = {
                        folder: command.folder, count,
                        dispatchMs: distribution(dispatch), twoFrameCompletionMs: distribution(commit),
                        method: 'Programmatic DOM clicks; dispatch excludes React commit, two-frame completion includes React update and two requestAnimationFrame boundaries. Not OS input-to-display latency.',
                        ...inspect(),
                    };
                } else if (command.action === 'type') {
                    const path = host.__MAKEPROJECT_LAB__.getState().file;
                    const instance = host.__makeprojectEditors.get(`source/files/${path}`);
                    if (!instance?.getModel()) throw new Error(`File editor is not mounted: ${path}`);
                    instance.focus();
                    await twoFrames();
                    const model: number[] = [];
                    const commit: number[] = [];
                    for (let i = 0; i < count; i++) {
                        const column = Math.min(4, instance.getModel()!.getLineMaxColumn(1));
                        const start = performance.now();
                        instance.executeEdits('benchmark', [{range: {startLineNumber: 1, startColumn: column, endLineNumber: 1, endColumn: column}, text: 'x'}]);
                        model.push(performance.now() - start);
                        await twoFrames();
                        commit.push(performance.now() - start);
                        await delay(Math.max(0, (command.intervalMs ?? 40) - (performance.now() - start)));
                    }
                    // Include the final debounced preview in the surrounding resource phase.
                    await delay(250);
                    await until(() => !host.__MAKEPROJECT_LAB__.getPending(), 'preview after typing');
                    detail = {
                        path, count, intervalMs: command.intervalMs ?? 40,
                        modelMs: distribution(model), twoFrameCompletionMs: distribution(commit),
                        method: 'Programmatic Monaco executeEdits calls; model duration includes content handlers, two-frame completion adds React/UI update and animation frame waits. No OS keyboard delivery or compositor timing is measured.',
                        ...inspect(),
                    };
                } else if (command.action === 'focus') {
                    const path = host.__MAKEPROJECT_LAB__.getState().file;
                    const instance = host.__makeprojectEditors.get(`source/files/${path}`);
                    if (!instance) throw new Error(`File editor is not mounted: ${path}`);
                    instance.focus();
                    detail = inspect();
                } else if (command.action === 'foreground' || command.action === 'hide') {
                    await invoke('benchmark_visibility', {visible: command.action === 'foreground'});
                    detail = inspect();
                } else if (command.action === 'inspect') detail = inspect();
                else throw new Error(`Unknown benchmark action: ${command.action}`);
                await emit({event: 'result', seq: command.seq, action: command.action, ok: true, ...detail});
            } catch (error) {
                await emit({event: 'result', seq: command.seq, action: command.action, ok: false, error: String(error)});
            }
        }
    } catch (error) {
        await emit({event: 'fatal', error: String(error)});
    }
}
