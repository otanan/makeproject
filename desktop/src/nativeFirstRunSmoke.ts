import {invoke} from '@tauri-apps/api/core';
import type {MigrationStatus, LibrarySnapshot} from './serviceTypes';
import type {SavedState} from './workspaceState';
import {inspectEditor} from './startupProfile';

interface AppProbe {
    getLibraryReady(): boolean;
    getState(): SavedState;
    flushDraft(): Promise<void>;
}
const host = window as unknown as {__MAKEPROJECT_LAB__?: AppProbe};
const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
async function until(test: () => unknown, description: string) {
    const deadline = performance.now() + 10000;
    while (!test() && performance.now() < deadline) await delay(25);
    if (!test()) throw new Error(`Timed out: ${description}`);
}
async function request<T>(action: string) {
    const response = await invoke<{ok: boolean; data: T; error?: {message: string}}>('library_request', {request: {version: 1, action}});
    if (!response.ok) throw new Error(response.error?.message || 'Library request failed');
    return response.data;
}

/** Loaded only for the validated, opt-in native first-run fixture launch. */
export async function runNativeFirstRunSmoke(runtime: Record<string, unknown>) {
    const checks: {name: string; passed: boolean; detail?: unknown}[] = [];
    const measurements: Record<string, unknown> = {};
    const check = (name: string, passed: boolean, detail?: unknown) => {
        checks.push({name, passed, detail});
        if (!passed) throw new Error(name);
    };
    try {
        check('First-run app starts with its native window hidden', runtime.startup_window_visible === false, runtime.startup_window_visible);
        await until(() => document.querySelector('dialog[open].migration-dialog') && host.__MAKEPROJECT_LAB__, 'first-run migration chooser');
        const status = await request<MigrationStatus>('migration_status');
        check('Native chooser uses a required migration in a disposable library', status.required && /^(\/private)?\/tmp\//.test(status.destination), status.destination);
        check('No editor or ready workspace is exposed before migration', !host.__MAKEPROJECT_LAB__!.getLibraryReady() && !document.querySelector('[data-testid="yaml-editor"] .monaco-editor'));
        let revealed = await invoke<Record<string, unknown>>('runtime_info');
        for (let i = 0; i < 100 && revealed.startup_window_visible !== true; i++) {
            await delay(25);
            revealed = await invoke<Record<string, unknown>>('runtime_info');
        }
        measurements.chooserWindow = revealed;
        check('Chooser readiness reveals the actual native window', revealed.startup_window_visible === true && Number(revealed.startup_readiness_requested_us) > 0, revealed);
        check('Background first-run check does not focus the native window', revealed.startup_window_focused === false);
        const viable = status.candidates.find(candidate => !candidate.error);
        const selected = document.querySelector<HTMLInputElement>('input[name="migration-source"]:checked');
        let choice: string;
        if (viable) {
            choice = status.recommended || viable.id;
            check('Native chooser preselects the recommended existing library', selected?.value === choice);
        } else {
            check('An unreadable source exposes its error without silently selecting examples', !!document.querySelector('.migration-option .form-error') && selected?.value !== 'fresh');
            const button = document.querySelector<HTMLButtonElement>('.migration-dialog .primary-button');
            check('Unreadable source cannot be copied', button?.disabled === true);
            document.querySelector<HTMLInputElement>('input[name="migration-source"][value="fresh"]')!.click();
            await until(() => document.querySelector<HTMLInputElement>('input[name="migration-source"]:checked')?.value === 'fresh', 'explicit Fresh choice');
            choice = 'fresh';
        }
        measurements.selectedSource = choice;
        document.querySelector<HTMLButtonElement>('.migration-dialog .primary-button')!.click();
        await until(() => host.__MAKEPROJECT_LAB__!.getLibraryReady() && !document.querySelector('dialog[open].migration-dialog'), 'copied library adoption');
        check('Copy and continue adopts the library through the actual UI', host.__MAKEPROJECT_LAB__!.getLibraryReady());
        const snapshot = await request<LibrarySnapshot>('load');
        measurements.snapshot = {projects: Object.keys(snapshot.workspace.projects), files: Object.keys(snapshot.workspace.files), settings: snapshot.settings,
            imported: snapshot.imported, appearance: host.__MAKEPROJECT_LAB__!.getState().appearance,
            fontSize: host.__MAKEPROJECT_LAB__!.getState().fontSize, resourcesCollapsed: host.__MAKEPROJECT_LAB__!.getState().resourcesCollapsed};
        check('Migration completion disables future first-run discovery', !(await request<MigrationStatus>('migration_status')).required);
        await until(() => inspectEditor('yaml-editor').positioned && inspectEditor('yaml-editor').syntaxColored, 'native imported Monaco geometry and colors');
        const rendering = inspectEditor('yaml-editor');
        measurements.editorRendering = rendering;
        check('Imported editor has positioned lines and a right-aligned gutter', rendering.positioned, rendering);
        check('Imported editor has multiple computed syntax colors', rendering.syntaxColored, rendering.colors);
        // Exercise the real tree/model switch, not an editor.render/layout repair.
        const current = host.__MAKEPROJECT_LAB__!.getState().project;
        const next = Object.keys(snapshot.workspace.projects).find(path => path !== current);
        if (next) {
            const item = [...document.querySelectorAll<HTMLElement>('[data-testid="project-tree"] [data-path]')].find(item => item.dataset.path === next);
            if (item) {
                item.click();
                await until(() => host.__MAKEPROJECT_LAB__!.getState().project === next && inspectEditor('yaml-editor').positioned && inspectEditor('yaml-editor').syntaxColored, 'native template switch rendering');
                check('Changing imported templates preserves native editor geometry and highlighting', true);
            }
        }
        await host.__MAKEPROJECT_LAB__!.flushDraft();
        const final = await invoke<Record<string, unknown>>('runtime_info');
        check('Completing migration keeps the background test unfocused', final.startup_window_focused === false);
    } catch (error) {
        checks.push({name: 'Native first-run migration suite completed', passed: false, detail: String(error)});
    }
    await invoke('write_test_report', {report: {runtime, checks, measurements, passed: checks.every(check => check.passed), userAgent: navigator.userAgent}});
}
