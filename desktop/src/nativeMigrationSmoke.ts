import {invoke} from '@tauri-apps/api/core';
import type {PreviewRequest, PreviewResult, Workspace} from './types';
import type {ManagementResult, LibraryOperation, OutputStatus, OutputChoice, LibraryLocationInfo} from './serviceTypes';
import {DEFAULT_STATE} from './workspaceState';
import type {SavedState} from './workspaceState';
import type {editor} from 'monaco-editor/editor/editor.api';

interface Snapshot {
    workspace: Workspace;
    revision: string;
    root: string;
    settings: Record<string, unknown>;
    session: Record<string, unknown> | null;
    location?: LibraryLocationInfo;
}

interface Reply<T> {
    ok: boolean;
    data?: T;
    error?: {message: string; code?: string};
}

async function checkNativeMenus(runtime: Record<string, unknown>, check: (name: string, passed: boolean, detail?: unknown) => void) {
    const host = window as unknown as {
        __MAKEPROJECT_LAB__: {
            getState(): SavedState;
            getDirty(): boolean;
            flushDraft(): Promise<void>;
            loadLibrary(): Promise<void>;
            resetSamples(): void;
        };
        __makeprojectEditors: Map<string, editor.IStandaloneCodeEditor>;
    };
    const wait = async (predicate: () => unknown, description: string) => {
        for (let attempt = 0; attempt < 200; attempt++) {
            if (predicate()) return;
            await new Promise(resolve => setTimeout(resolve, 25));
        }
        throw new Error(`Native menu check timed out: ${description}`);
    };
    const dispatch = (action: string) => invoke('native_test_menu_action', {action});
    const closeDialog = async () => {
        document.querySelector<HTMLButtonElement>('dialog[open] button[aria-label="Close dialog"]')?.click();
        await wait(() => !document.querySelector('dialog[open]'), 'closing dialog');
    };
    // The stress suite starts with resetSamples(), so restoring its large-file
    // and folder demos correctly returns to an ephemeral sample workspace.
    // Structural commands are intentionally disabled there. Enter the saved
    // disposable library explicitly before testing native management commands.
    await host.__MAKEPROJECT_LAB__.loadLibrary();
    await wait(() => !document.querySelector('.demo-banner')
        && document.querySelector<HTMLButtonElement>('button[aria-label="New project template"]')?.disabled === false,
    'saved library after temporary demos');
    check('Native menu workflows use the saved library rather than a temporary demo',
        !Object.keys(host.__MAKEPROJECT_LAB__.getState().workspace.files).some(path => path.startsWith('_Benchmarks/')));
    const commands = runtime.menu_commands as {action: string; accelerator: string | null}[];
    const actions = new Set(commands?.map(command => command.action));
    check('Native menu manifest includes editing, export, generation and settings commands',
        ['save', 'export-project', 'generate', 'settings', 'history', 'undo', 'redo', 'select-all', 'close'].every(action => actions.has(action))
        && commands?.find(command => command.action === 'save')?.accelerator === 'CmdOrCtrl+S', commands);

    await dispatch('settings');
    await wait(() => document.querySelector('dialog[open] h2')?.textContent === 'Settings', 'Settings menu event');
    check('Native Settings menu event opens the shared settings dialog', true);
    await closeDialog();
    await dispatch('history');
    await wait(() => document.querySelector('dialog[open] h2')?.textContent === 'What’s new', 'release history menu event');
    check('Native What’s New event opens release history', true);
    await closeDialog();

    await dispatch('new-project');
    await wait(() => document.querySelector('dialog[open] h2')?.textContent === 'New project template', 'New Project menu event');
    const name = document.querySelector<HTMLInputElement>('dialog[open] input[aria-label="Name"]')!;
    check('Native New Project event focuses the naming field', document.activeElement === name);
    await dispatch('select-all');
    await wait(() => name.selectionStart === 0 && name.selectionEnd === name.value.length, 'native input Select All');
    check('Native Select All respects a dialog text field', true);
    const previousName = name.value;
    document.execCommand('insertText', false, 'Native input undo check');
    await wait(() => name.value === 'Native input undo check', 'native input edit');
    await dispatch('undo');
    await wait(() => name.value === previousName, 'native input undo');
    check('Native Undo respects a dialog text field', true);
    await closeDialog();

    const state = host.__MAKEPROJECT_LAB__.getState();
    const source = host.__makeprojectEditors.get(`source/files/${state.file}`);
    if (!source) throw new Error('The file template editor is unavailable for native menu checks.');
    const original = source.getValue();
    const edited = `// Native menu save fixture\n${original}`;
    source.focus();
    source.pushUndoStop();
    source.executeEdits('native-menu', [{range: {startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: 1}, text: '// Native menu save fixture\n'}]);
    source.pushUndoStop();
    await wait(() => host.__MAKEPROJECT_LAB__.getDirty(), 'native editor edit');
    await dispatch('undo');
    await wait(() => source.getValue() === original, 'native model undo');
    await dispatch('redo');
    await wait(() => source.getValue() === edited, 'native model redo');
    check('Native Undo and Redo operate on the focused Monaco file model', true);
    await dispatch('select-all');
    await wait(() => source.getSelection()?.equalsRange(source.getModel()!.getFullModelRange()), 'native model Select All');
    check('Native Select All selects the complete Monaco document', true);
    await dispatch('save');
    await wait(() => !host.__MAKEPROJECT_LAB__.getDirty(), 'native Save completion');
    const saved = await invoke<Reply<Snapshot>>('library_request', {request: {version: 1, action: 'load'}});
    check('Native Save command persists the current file edit through the durable service', saved.data?.workspace.files[state.file] === edited);
    source.setValue(original);
    await wait(() => host.__MAKEPROJECT_LAB__.getDirty(), 'restoring native menu fixture');
    await dispatch('save');
    await wait(() => !host.__MAKEPROJECT_LAB__.getDirty(), 'restoring saved native menu fixture');
    await host.__MAKEPROJECT_LAB__.flushDraft();
    // The remainder of this suite exercises the service directly. Suspend UI
    // recovery autosaves so a pending UI draft cannot overwrite those fixtures.
    host.__MAKEPROJECT_LAB__.resetSamples();
    await wait(() => !!document.querySelector('.demo-banner'), 'returning to isolated sample view');
}

/** Run only from the opt-in native suite, in the host's disposable library. */
export async function runNativeMigrationSmoke(runtime: Record<string, unknown>) {
    const checks: {name: string; passed: boolean; detail?: unknown}[] = [];
    const artifacts: Record<string, unknown> = {};
    const check = (name: string, passed: boolean, detail?: unknown) => {
        checks.push({name, passed, detail});
        if (!passed) throw new Error(name);
    };
    let locationToken = '';
    const raw = <T,>(action: string, payload: Record<string, unknown> = {}) =>
        invoke<Reply<T>>('library_request', {request: {version: 1, action, expectedLocation: locationToken, ...payload}});
    const call = async <T,>(action: string, payload: Record<string, unknown> = {}): Promise<T> => {
        const response = await raw<T>(action, payload);
        if (!response.ok) throw new Error(response.error?.message || 'Service request failed');
        return response.data as T;
    };
    let initial: Snapshot | undefined;
    try {
        initial = await call<Snapshot>('load');
        check('Native migration tests use a disposable library',
            /^(\/private)?\/tmp\//.test(initial.root) || /^(\/private)?\/var\/folders\//.test(initial.root), initial.root);
        await checkNativeMenus(runtime, check);
        initial = await call<Snapshot>('load');
        const workspace = structuredClone(initial.workspace);
        const yaml = '# ---\n# fields:\n#   - token: venue\n#     label: Venue\n#     default: Conference\n# ---\n- folder: Native migration\n  contents:\n    - file: result.txt\n      template: _Migration/example.txt\n';
        workspace.projects['_Migration/Native.yaml'] = yaml;
        workspace.files['_Migration/example.txt'] = 'Saved template';
        const saved = await call<Snapshot>('save', {
            workspace, expectedRevision: initial.revision, settings: initial.settings,
        });
        check('Native service persists template bytes',
            (await call<Snapshot>('load')).workspace.files['_Migration/example.txt'] === 'Saved template');
        const stale = await raw('save', {workspace: initial.workspace, expectedRevision: initial.revision});
        check('Native saves reject a stale revision', !stale.ok, stale.error);
        check('Rejected save preserves the newer template',
            (await call<Snapshot>('load')).revision === saved.revision);
        await call('session', {state: {migrationRecovery: 'unsaved text'}});
        check('Native session recovery persists independently of saved templates',
            (await call<Snapshot>('load')).session?.migrationRecovery === 'unsaved text');

        const request: PreviewRequest = {
            revision: 19001, yaml, title: 'Native migration', tokens: {},
            files: {...workspace.files, '_Migration/example.txt': 'Value: {mp.py: decorate(2 + 3)}\nVenue: {mp:venue}\nToken: {mp:answer}'},
            projects: workspace.projects,
            settings: {
                python_interpreter: '',
                python_preamble: "def decorate(value):\n    return f'value={value}'",
                custom_tokens: {answer: {type: 'python', value: '6 * 7'}},
            },
        };
        const preview = await invoke<PreviewResult>('preview', {request});
        const expected = 'Value: value=5\nVenue: Conference\nToken: 42';
        check('Native preview combines metadata defaults, Python preamble and custom Python tokens',
            preview.tree[0]?.children?.[0]?.content === expected, preview.error || preview.tree);
        check('Native preview returns actual metadata fields', preview.fields?.some(field => field.token === 'venue') === true);

        const destination = runtime.native_test_output_dir;
        if (typeof destination !== 'string') throw new Error('Native test output directory is missing.');
        const generated = await call<{files: string[]}>('generate', {request, destination});
        check('Native generation writes from the unsaved snapshot',
            generated.files.some(path => path.endsWith('result.txt')), generated);
        artifacts.generatedFile = `${destination}/Native migration/result.txt`;
        artifacts.expectedContent = expected;
        const duplicate = await raw('generate', {request, destination});
        check('Native generation refuses existing output instead of overwriting it', !duplicate.ok, duplicate.error);

        // Native output jobs render once into a reviewable snapshot and can be
        // cancelled without restarting the durable library service.
        const waitForJob = async (initialStatus: OutputStatus, state: OutputStatus['state']) => {
            let status = initialStatus;
            for (let attempt = 0; attempt < 200; attempt++) {
                if (status.state === state) return status;
                if (status.state === 'error' || status.state === 'cancelled' || status.state === 'complete') {
                    throw new Error(`Output ${status.jobId} reached ${status.state}, expected ${state}: ${status.error?.message || ''}`);
                }
                await new Promise(resolve => setTimeout(resolve, 25));
                status = await call<OutputStatus>('output_status', {jobId: status.jobId});
            }
            throw new Error(`Output ${status.jobId} did not reach ${state}.`);
        };
        const startJob = (content: string) => call<OutputStatus>('generation_start', {
            destination, selectedPath: 'Job output/job-output.txt',
            request: {
                revision: 19010, yaml: '- folder: Job output\n  contents:\n    - file: job-output.txt\n      template: example.txt\n',
                title: '', tokens: {}, files: {'example.txt': content},
            },
        });
        const commitJob = async (job: OutputStatus, choices: Record<string, OutputChoice> = {}) =>
            waitForJob(await call<OutputStatus>('output_commit', {jobId: job.jobId, choices}), 'complete');
        const prepared = await waitForJob(await startJob('Generated {mp.py: 2 + 3}'), 'review');
        check('Native selected-file generation produces a review plan before writing',
            prepared.conflicts.length === 0 && prepared.progress.total === 1);
        const committed = await commitJob(prepared);
        check('Native selected-file generation writes just the chosen basename',
            committed.files?.length === 1 && committed.files[0] === 'job-output.txt', committed);
        const existing = await waitForJob(await startJob('Kept copy {mp.py: 6 * 7}'), 'review');
        check('Native output reports an existing-file conflict for explicit review',
            existing.conflicts.length === 1 && existing.conflicts[0].path === 'job-output.txt' && existing.conflicts[0].canOverwrite);
        const kept = await commitJob(existing, {'job-output.txt': 'keep-both'});
        check('Native Keep Both writes a distinct output filename',
            kept.files?.length === 1 && kept.files[0] === 'job-output (2).txt', kept);
        const replace = await waitForJob(await startJob('Approved replacement'), 'review');
        await commitJob(replace, {'job-output.txt': 'overwrite'});
        const skipped = await waitForJob(await startJob('Skipped content'), 'review');
        const skippedResult = await commitJob(skipped, {'job-output.txt': 'skip'});
        check('Native Skip completes without writing the conflicting file', skippedResult.files?.length === 0, skippedResult);

        const binaryPayload = btoa(String.fromCharCode(0, 1, 127, 128, 255, 10, 13));
        const rawContent = 'Raw template {mp.py: 1 + 2}\n';
        const exportWorkspace: Workspace = {
            projects: {}, files: {'_Export/raw.txt': rawContent},
            folders: ['_Export', '_Export/empty'], binaryFiles: {'_Export/image.bin': binaryPayload},
        };
        const rawFolder = await waitForJob(await call<OutputStatus>('export_start', {
            workspace: exportWorkspace, collection: 'files', path: '_Export', destination,
        }), 'review');
        const exported = await commitJob(rawFolder);
        check('Native library-folder export preserves its raw text and binary file inventory',
            exported.files?.length === 2 && exported.files.includes('_Export/raw.txt') && exported.files.includes('_Export/image.bin'), exported);
        const rawFile = await waitForJob(await call<OutputStatus>('export_start', {
            workspace: exportWorkspace, collection: 'files', path: '_Export/raw.txt', destination,
        }), 'review');
        const exportedFile = await commitJob(rawFile);
        check('Native single-template export writes only the selected basename',
            exportedFile.files?.length === 1 && exportedFile.files[0] === 'raw.txt', exportedFile);
        artifacts.outputJobFiles = [
            {path: 'job-output.txt', expectedBase64: btoa('Approved replacement')},
            {path: 'job-output (2).txt', expectedBase64: btoa('Kept copy 42')},
            {path: '_Export/raw.txt', expectedBase64: btoa(rawContent)},
            {path: '_Export/image.bin', expectedBase64: binaryPayload},
            {path: 'raw.txt', expectedBase64: btoa(rawContent)},
        ];
        artifacts.outputJobFolders = ['_Export/empty'];

        const cancellable = await call<OutputStatus>('generation_start', {
            destination, request: {
                revision: 19011, yaml: '- file: never-write.txt\n  template: slow.txt\n',
                title: '', tokens: {}, files: {'slow.txt': '{mp.py: (__import__("time").sleep(5), "done")[1]}'},
            },
        });
        await new Promise(resolve => setTimeout(resolve, 120));
        await call('session', {state: {migrationRecovery: 'saved during output generation'}});
        await waitForJob(await call<OutputStatus>('output_cancel', {jobId: cancellable.jobId}), 'cancelled');
        const afterCancel = await call<Snapshot>('load');
        check('Cancelling native generation preserves the durable service and its session write',
            afterCancel.session?.migrationRecovery === 'saved during output generation');
        const afterSave = await call<Snapshot>('save', {
            workspace: afterCancel.workspace, settings: afterCancel.settings, expectedRevision: afterCancel.revision,
        });
        check('Native library Save still works after output cancellation', afterSave.revision === afterCancel.revision);
        artifacts.absentOutputPaths = ['never-write.txt', 'Job output'];

        // Exercise the packaged durable service, including disk-based imports.
        // The rendered output above doubles as a real native import fixture.
        let managedSnapshot = await call<Snapshot>('load');
        let managedSession = {
            version: 1 as const, baseRevision: managedSnapshot.revision, dirty: true,
            state: {...structuredClone(DEFAULT_STATE), workspace: structuredClone(managedSnapshot.workspace)},
        };
        managedSession.state.file = '_Migration/example.txt';
        managedSession.state.workspace.files['_Migration/example.txt'] = 'Unsaved native edit';
        const manage = async (operation: LibraryOperation) => {
            const response = await call<ManagementResult>('manage', {
                expectedRevision: managedSnapshot.revision, session: managedSession, operation,
            });
            managedSnapshot = response.snapshot as unknown as Snapshot;
            managedSession = response.session;
            return response;
        };
        const renamed = await manage({kind: 'rename', collection: 'files', path: '_Migration/example.txt', destination: '_Migration/renamed.txt'});
        check('Native rename updates references in saved projects',
            renamed.snapshot.workspace.projects['_Migration/Native.yaml'].includes('_Migration/renamed.txt'));
        check('Native rename preserves the saved bytes and separate unsaved draft',
            renamed.snapshot.workspace.files['_Migration/renamed.txt'] === 'Saved template'
            && renamed.session.state.workspace.files['_Migration/renamed.txt'] === 'Unsaved native edit'
            && renamed.session.state.file === '_Migration/renamed.txt');
        await manage({kind: 'create_folder', collection: 'files', destination: '_Native imports'});
        const imported = await manage({kind: 'import_paths', collection: 'files', targetFolder: '_Native imports', paths: [`${destination}/Native migration`]});
        check('Native folder import reads actual generated bytes into the chosen folder',
            imported.snapshot.workspace.files['_Native imports/Native migration/result.txt'] === expected);
        const moved = await manage({kind: 'move', collection: 'files', path: '_Migration', destination: '_Native imports/References'});
        check('Native folder move updates descendant references and draft selection',
            moved.snapshot.workspace.projects['_Migration/Native.yaml'].includes('_Native imports/References/renamed.txt')
            && moved.session.state.file === '_Native imports/References/renamed.txt');
        const deleted = await manage({kind: 'delete', collection: 'files', path: '_Native imports/Native migration'});
        check('Native folder delete keeps unrelated draft text',
            deleted.snapshot.workspace.files['_Native imports/Native migration/result.txt'] === undefined
            && deleted.session.state.workspace.files['_Native imports/References/renamed.txt'] === 'Unsaved native edit');
        check('Native management session survives service reload',
            JSON.stringify((await call<Snapshot>('load')).session) === JSON.stringify(deleted.session));

        const slow = invoke<PreviewResult>('preview', {request: {
            revision: 19002, yaml: '- file: slow.txt\n  content: "{mp.py: __import__(\'time\').sleep(4)}"',
            title: '', tokens: {}, files: {},
        }});
        await new Promise(resolve => setTimeout(resolve, 120));
        await call('session', {state: {migrationRecovery: 'saved during preview'}});
        await invoke('cancel_preview');
        await slow;
        check('Cancelling Python preview cannot cancel durable session writes',
            (await call<Snapshot>('load')).session?.migrationRecovery === 'saved during preview');

        // Whole-library routing must also work through the packaged worker,
        // independently of the browser's source-worker integration checks.
        const originalLocation = await call<LibraryLocationInfo>('get_location');
        const beforeCopy = await call<Snapshot>('load');
        const copySession = {
            version: 1, baseRevision: beforeCopy.revision, dirty: true,
            state: {...structuredClone(DEFAULT_STATE), workspace: structuredClone(beforeCopy.workspace), settings: beforeCopy.settings},
        };
        copySession.state.workspace.files['native-draft.txt'] = 'Native portable draft';
        const copied = await call<Snapshot>('configure_location', {
            destination: `${destination}/Portable Lab library`, mode: 'copy',
            expectedRevision: beforeCopy.revision, session: copySession, operationId: crypto.randomUUID(),
        });
        locationToken = copied.location!.token;
        check('Native library copy activates one complete folder and carries its unsaved draft',
            copied.root === `${destination}/Portable Lab library` && !!locationToken
            && (copied.session?.state as SavedState).workspace.files['native-draft.txt'] === 'Native portable draft'
            && copied.workspace.files['native-draft.txt'] === undefined);
        const oldClient = await raw('session', {state: {incorrect: true}, expectedLocation: originalLocation.token});
        check('Native library rejects recovery writes from the old location',
            !oldClient.ok && oldClient.error?.code === 'LOCATION_CHANGED');
        const resolved = await call<{path: string}>('resolve_library_path', {collection: 'files', path: '_Native imports/References/renamed.txt'});
        check('Native Finder resolution follows the active library', resolved.path.startsWith(copied.root + '/library/files/'));
        const reopened = await call<Snapshot>('configure_location', {
            destination: originalLocation.root, mode: 'existing', operationId: crypto.randomUUID(),
            expectedRevision: copied.revision, session: {
                version: 1, baseRevision: copied.revision, dirty: false,
                state: {...copySession.state, workspace: copied.workspace, settings: copied.settings},
            },
        });
        locationToken = reopened.location!.token;
        check('Native reopening the original library restores its saved files and recovery draft',
            reopened.root === originalLocation.root
            && reopened.workspace.files['native-draft.txt'] === undefined
            && (reopened.session?.state as SavedState).workspace.files['native-draft.txt'] === 'Native portable draft');
        artifacts.libraryLocation = {copiedRoot: copied.root, restoredRoot: reopened.root, staleWritesRejected: true};

    } catch (error) {
        checks.push({name: 'Native migration suite completed', passed: false, detail: String(error)});
    } finally {
        if (initial && (/^(\/private)?\/tmp\//.test(initial.root) || /^(\/private)?\/var\/folders\//.test(initial.root))) {
            try {
                const latest = await call<Snapshot>('load');
                await call('save', {workspace: initial.workspace, settings: initial.settings, expectedRevision: latest.revision});
                await call('session', {state: initial.session || {}});
            } catch (error) {
                checks.push({name: 'Restore isolated native fixture', passed: false, detail: String(error)});
            }
        }
    }
    return {checks, artifacts};
}
