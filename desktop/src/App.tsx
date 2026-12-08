import {useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import {markStartup} from './startupProfile';
import {revealStartupWindow} from './startupWindow';
import type {CSSProperties} from 'react';
import {Splitter} from './Splitter';
import {Editor, editorForMenu, focusEditor} from './Editor';
import {Tree} from './Tree';
import {Modal} from './Modal';
import {MigrationDialog} from './MigrationDialog';
import {useDiagnostics} from './diagnostics';
import {SettingsPanel} from './SettingsPanel';
import {MoveDialog} from './MoveDialog';
import {MediaPreview} from './MediaPreview';
import {uploadAsset} from './assetUpload';
import {TokenPanel} from './TokenPanel';
import {ReleaseHistory} from './ReleaseHistory';
import {UpdatePanel} from './UpdatePanel';
import {updaterInstall} from './updaterBridge';
import {OutputDialog, type OutputSelection} from './OutputDialog';
import {ImportDialog} from './ImportDialog';
import type {TreeAction} from './Tree';
import {Icon} from './icons';
import {INITIAL_WORKSPACE, buildTree, flattenFiles, languageFor} from './fixtures';
import {preview, isDesktop, chooseDirectory, chooseImportPaths, revealLibraryPath, closeApp, onCloseRequested, onMenuAction, chooseInterpreter, revealLibraryRoot} from './bridge';
import {useLibrary} from './useLibrary';
import {useNativeFileDrop, readDroppedEntries, readSelectedFiles} from './fileImports';
import type {Collection, LibraryOperation, ImportOperation, ImportReview, ImportChoice} from './serviceTypes';
import {DEFAULT_STATE, normalizeState} from './workspaceState';
import type {SavedState, Layout} from './workspaceState';
import type {PreviewResult, PreviewError, PreviewRequest, Workspace, TreeNode} from './types';
import './styles.css';
import './settings.css';

const PROJECT_EXPANDED = ['Typst'];
const FILE_EXPANDED = ['typst', 'typst/preamble', 'assets'];
type Dialog = 'import-conflicts' | 'move-to' | 'updates' | 'install-update' | 'location' | 'history' | 'settings' | 'help' | 'new-project' | 'new-file' | 'new-folder' | 'generate' | 'import' | 'close' | 'reload' | 'rename' | 'duplicate' | 'delete' | null;

function useStableCallback<Args extends unknown[]>(callback: (...args: Args) => void) {
    const latest = useRef(callback);
    latest.current = callback;
    return useCallback((...args: Args) => latest.current(...args), []);
}

function mimeFor(path: string): string {
    return ({png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', svg: 'image/svg+xml', avif: 'image/avif', bmp: 'image/bmp', pdf: 'application/pdf'} as Record<string, string>)[path.split('.').at(-1)?.toLowerCase() || ''] || 'application/octet-stream';
}



function Search({label, value, onChange}: {label: string; value: string; onChange: (value: string) => void}) {
    return <label className="search"><Icon name="search" size={14} /><input aria-label={label} placeholder="Search templates" value={value} onChange={event => onChange(event.target.value)} />{value && <button type="button" aria-label={`Clear ${label}`} onClick={() => onChange('')}><Icon name="close" size={12} /></button>}</label>;
}

export default function App() {
    const diagnostics = useDiagnostics();
    useLayoutEffect(() => {markStartup('react-commit');}, []);
    const library = useLibrary();
    const {state, setState} = library;
    const [systemDark, setSystemDark] = useState(() => matchMedia('(prefers-color-scheme: dark)').matches);
    const [projectSearch, setProjectSearch] = useState('');
    const [fileSearch, setFileSearch] = useState('');
    const [resource, setResource] = useState<'files' | 'tokens'>('files');
    const [tokenSelection, setTokenSelection] = useState('');
    const [tokenSearch, setTokenSearch] = useState('');
    const [result, setResult] = useState<PreviewResult | null>(null);
    const [resultProject, setResultProject] = useState<string | undefined>();
    const [pending, setPending] = useState(true);
    const [outputPath, setOutputPath] = useState('');
    const [dialog, setDialog] = useState<Dialog>(null);
    const [locationChange, setLocationChange] = useState<{destination: string; mode: 'copy' | 'existing'} | null>(null);
    const [locationError, setLocationError] = useState('');
    const [updateError, setUpdateError] = useState('');
    const [draftName, setDraftName] = useState('');
    const [nameError, setNameError] = useState('');
    const [entryContext, setEntryContext] = useState<{collection: Collection; folder: string; node: TreeNode | null}>({collection: 'files', folder: '', node: null});
    const [readingImport, setReadingImport] = useState(false);
    const importInFlight = useRef(false);
    const [pendingImport, setPendingImport] = useState<{operation: ImportOperation; review: ImportReview; location: string} | null>(null);
    const importInput = useRef<HTMLInputElement>(null);
    const folderInput = useRef<HTMLInputElement>(null);
    const importTarget = useRef<{collection: Collection; folder: string}>({collection: 'files', folder: ''});
    const [cursor, setCursor] = useState({lineNumber: 1, column: 1});
    const [refresh, setRefresh] = useState(0);
    const [reveal, setReveal] = useState<{path: string; line: number} | null>(null);
    const [mediaSource, setMediaSource] = useState(false);
    const [notice, setNotice] = useState('');
    const [destination, setDestination] = useState('');
    const [outputSelection, setOutputSelection] = useState<OutputSelection | null>(null);
    const closeAllowed = useRef(false);
    const closing = useRef(false);
    const revision = useRef(0);
    const previewedLibrary = useRef<string | null>(null);
    const previousState = useRef<SavedState | null>(null);
    const previousWasEphemeral = useRef(false);
    const preparingDemo = useRef(false);
    const appearance = state.appearance === 'system' ? systemDark ? 'dark' : 'light' : state.appearance;
    const libraryIdentity = library.snapshot?.location?.token || library.snapshot?.root || 'initial';
    const project = state.workspace.projects[state.project] !== undefined ? state.project : Object.keys(state.workspace.projects)[0];
    const file = state.workspace.files[state.file] !== undefined || state.workspace.binaryFiles?.[state.file] !== undefined ? state.file : Object.keys(state.workspace.files)[0] || Object.keys(state.workspace.binaryFiles || {})[0] || '';
    const binary = state.workspace.binaryFiles?.[file];
    const yaml = state.workspace.projects[project] || '';
    const fileText = state.workspace.files[file] || '';
    const generatedFiles = useMemo(() => flattenFiles(result?.tree || []), [result]);
    const output = generatedFiles.find(node => node.path === outputPath) || generatedFiles.find(node => node.sourceTemplate === file) || generatedFiles.filter(node => !node.dataUrl && !node.asset).at(-1) || generatedFiles.at(-1);
    // Tree contents and completions depend on inventory, not on every text edit.
    const projectInventory = JSON.stringify(Object.keys(state.workspace.projects));
    const fileInventory = JSON.stringify([...Object.keys(state.workspace.files), ...Object.keys(state.workspace.binaryFiles || {})]);
    const projectFolderInventory = JSON.stringify(state.workspace.projectFolders || []);
    const folderInventory = JSON.stringify(state.workspace.folders);
    const tokenInventory = JSON.stringify([...new Set([...Object.keys(state.tokens), ...Object.keys(state.settings.custom_tokens), ...(result?.fields || []).map(field => field.token)])]);
    const projects = useMemo(() => buildTree(Object.fromEntries((JSON.parse(projectInventory) as string[]).map(path => [path, ''])), JSON.parse(projectFolderInventory), true), [projectInventory, projectFolderInventory]);
    const files = useMemo(() => buildTree(Object.fromEntries((JSON.parse(fileInventory) as string[]).map(path => [path, ''])), JSON.parse(folderInventory)), [fileInventory, folderInventory]);
    const catalog = useMemo(() => ({files: JSON.parse(fileInventory) as string[], folders: JSON.parse(folderInventory) as string[], projects: JSON.parse(projectInventory) as string[], tokens: ['title', 'filename', 'file_stem', 'file_ext', ...JSON.parse(tokenInventory)]}), [fileInventory, folderInventory, projectInventory, tokenInventory]);
    const patch = useCallback((update: Partial<SavedState>) => setState(current => ({...current, ...update})), []);
    const closeProjects = useStableCallback((paths: string[]) => setState(current => ({...current, treeState: {...current.treeState, projects: paths}})));
    const closeFiles = useStableCallback((paths: string[]) => setState(current => ({...current, treeState: {...current.treeState, files: paths}})));
    const closePreview = useStableCallback((paths: string[]) => setState(current => ({...current, treeState: {...current.treeState, preview: {...current.treeState.preview, [project || '']: paths}}})));
    const selectProject = useCallback((node: TreeNode) => {
        setState(current => {
            if (current.project === node.path) return current;
            const projectDetails = {...current.projectDetails, [current.project]: {title: current.title, tokens: current.tokens}};
            const next = projectDetails[node.path] || {title: '', tokens: {}};
            return {...current, project: node.path, title: next.title, tokens: next.tokens, projectDetails};
        });
        setOutputPath('');
        setReveal(null);
    }, [setState]);
    const selectFile = useCallback((node: TreeNode) => {patch({file: node.path}); setMediaSource(false); setReveal(null);}, [patch]);
    const selectOutput = useCallback((node: TreeNode) => setOutputPath(node.path), []);
    const layout = (key: keyof Layout, value: number) => setState(current => {
        const available = Math.max(880, window.innerWidth);
        const cap = key === 'left' ? available - current.layout.right - 320 : key === 'right' ? available - current.layout.left - 320 : (key === 'library' || key === 'tokenLibrary') ? available - current.layout.left - current.layout.right - 180 : 100;
        return {...current, layout: {...current.layout, [key]: Math.min(value, cap)}};
    });
    const openResource = useCallback((next: 'files' | 'tokens') => {
        setResource(next);
        patch({resourcesCollapsed: false});
    }, [patch]);
    const toggleResources = () => {
        if (dialog || document.querySelector('dialog[open]')) return;
        const collapse = !state.resourcesCollapsed;
        patch({resourcesCollapsed: collapse});
        if (collapse) requestAnimationFrame(() => focusEditor(`projects/${project}`));
    };
    const changeFile = (value: string) => file && binary === undefined && setState(current => ({...current, workspace: {...current.workspace, files: {...current.workspace.files, [file]: value}}}));
    const changeYaml = (value: string) => project && setState(current => ({...current, workspace: {...current.workspace, projects: {...current.workspace.projects, [project]: value}}}));

    useEffect(() => {
        const media = matchMedia('(prefers-color-scheme: dark)');
        const update = () => setSystemDark(media.matches);
        media.addEventListener('change', update);
        return () => media.removeEventListener('change', update);
    }, []);
    useEffect(() => {document.documentElement.dataset.theme = appearance; document.documentElement.style.colorScheme = appearance;}, [appearance]);
    useEffect(() => {
        // Child editor effects have mounted the real library by this point.
        // A failed load must also reveal its recovery controls. Slow Python
        // previews must never hold the window or editing hostage.
        if (!library.ready && !library.error && !library.migration) return;
        markStartup('workspace-ready');
        void revealStartupWindow(appearance).catch(error => library.setError(String(error)));
    }, [library.ready, library.error, library.migration, appearance]);
    useEffect(() => {
        revision.current++;
        setResult(null); setPending(true); setOutputPath(''); setReveal(null);
        setMediaSource(false); setOutputSelection(null); setDestination('');
        setProjectSearch(''); setFileSearch(''); setTokenSelection(''); setTokenSearch(''); setCursor({lineNumber: 1, column: 1});
        setEntryContext({collection: 'files', folder: '', node: null});
        importTarget.current = {collection: 'files', folder: ''};
        setNameError('');
    }, [libraryIdentity]);
    useEffect(() => {
        if (!library.ready || library.installFrozen) {revision.current++; return;}
        const currentRevision = ++revision.current;
        setPending(true);
        const delay = previewedLibrary.current === libraryIdentity ? 180 : 0;
        const timer = setTimeout(() => {
            previewedLibrary.current = libraryIdentity;
            preview({revision: currentRevision, expectedLocation: library.snapshot?.location?.token || '', yaml, title: state.title, tokens: state.tokens, files: state.workspace.files, projects: state.workspace.projects, binaryFiles: state.workspace.binaryFiles, settings: state.settings}).then(response => {
                if (revision.current !== currentRevision) return;
                setResult(response);
                setResultProject(project);
                setPending(false);
                window.dispatchEvent(new CustomEvent('makeproject:preview', {detail: {elapsed_ms: response.elapsed_ms, revision: currentRevision, error: !!response.error}}));
            }).catch(error => {
                if (revision.current !== currentRevision) return;
                setPending(false);
                setResult({revision: currentRevision, tree: [], elapsed_ms: 0, error: {message: String(error)}});
                setResultProject(project);
            });
        }, delay);
        return () => clearTimeout(timer);
    }, [project, yaml, state.title, state.tokens, state.workspace.files, state.workspace.projects, state.workspace.binaryFiles, state.settings, refresh, library.ready, libraryIdentity, library.installFrozen]);
    const save = useCallback(async () => {
        try {await library.save(); setNotice('Templates and Python settings saved.'); return true;}
        catch {return false;}
    }, [library.save]);
    const finishClose = useCallback(async (discard = false) => {
        if (closing.current) return;
        closing.current = true;
        try {
            if (discard) await library.discard();
            else await library.flush();
            closeAllowed.current = true;
            await closeApp();
        } catch (error) {closeAllowed.current = false; library.setError(String(error));}
        finally {closing.current = false;}
    }, [library.discard, library.flush, library.setError]);
    const installUpdate = async (saveChanges: boolean) => {
        let resume: (() => void) | undefined;
        setUpdateError('');
        try {
            resume = await library.prepareForInstall(saveChanges);
            await updaterInstall();
        } catch (error) {
            resume?.();
            setUpdateError(error instanceof Error ? error.message : String(error));
        }
    };
    const requestClose = useCallback(() => {
        if (closeAllowed.current || library.installFrozen) return;
        if (library.migration) {
            if (library.busy) setNotice('Please wait for the library copy to finish.');
            else void finishClose();
            return;
        }
        if (!dialog && document.querySelector('dialog[open]')) {setNotice('Finish or cancel naming the token before closing.'); return;}
        if (dialog === 'generate' || dialog === 'import-conflicts') {setNotice('Finish or cancel the current operation before closing.'); return;}
        if (library.busy || readingImport || library.recoveryRequired) {setNotice('Please wait for the current operation to finish.'); return;}
        if (!library.ephemeral && library.isDirty()) setDialog('close');
        else void finishClose();
    }, [library.installFrozen, library.migration, library.busy, readingImport, library.recoveryRequired, library.ephemeral, library.isDirty, finishClose, dialog]);
    useEffect(() => {
        if (!isDesktop) return;
        let disposed = false;
        let unlisten: (() => void) | undefined;
        void onCloseRequested(requestClose).then(remove => {if (disposed) remove(); else unlisten = remove;});
        return () => {disposed = true; unlisten?.();};
    }, [requestClose]);
    useEffect(() => {
        const handler = (event: BeforeUnloadEvent) => {
            if (closeAllowed.current || (library.ephemeral && dialog !== 'generate')) return;
            if (dialog === 'generate' || dialog === 'import-conflicts' || library.dirty || library.busy || readingImport || library.recoveryRequired || library.draftStatus === 'Saving recovery draft…') {
                event.preventDefault();
                event.returnValue = '';
            }
        };
        window.addEventListener('beforeunload', handler);
        return () => window.removeEventListener('beforeunload', handler);
    }, [library.dirty, library.busy, readingImport, library.recoveryRequired, library.draftStatus, library.ephemeral, dialog]);
    useEffect(() => {if (!notice) return; const timer = setTimeout(() => setNotice(''), 6000); return () => clearTimeout(timer);}, [notice]);

    const loadDemo = useCallback(async (kind: 'large' | 'slow' | 'folders') => {
        if (preparingDemo.current || library.busy) return;
        preparingDemo.current = true;
        // Release the modal focus trap before awaiting disk recovery.
        setDialog(null);
        if (!previousState.current) {
            try {
                if (!library.ephemeral) {
                    // If a user edits while disk recovery is pending, protect that
                    // newer state too before entering an unsaved temporary demo.
                    let protectedState = await library.flush();
                    while (protectedState && protectedState !== library.getCurrentState()) protectedState = await library.flush();
                    if (!protectedState) throw new Error('The library changed while preparing the demo. Please try again.');
                }
            } catch (error) {preparingDemo.current = false; library.setError(String(error)); return;}
            previousState.current = structuredClone(library.getCurrentState());
            previousWasEphemeral.current = library.ephemeral;
        }
        const next = structuredClone(library.getCurrentState());
        if (kind === 'large') {
            const path = '_Benchmarks/large-file.typ';
            next.workspace.files[path] = '// 10,000-line editor sample — test search, selection and scrolling\n' + Array.from({length: 9999}, (_, index) => `// Line ${index + 2}: a well-behaved editor keeps typing responsive.`).join('\n');
            next.file = path;
            // Keep the small project preview to isolate editing from huge output generation.
        } else if (kind === 'slow') {
            next.workspace.files['python-demo.txt'] = `A one-second Python snippet:\n{mp.py: (__import__('time').sleep(1), 'Finished')[1]}\n\nEdit the expression while the preview runs.\nThe editor should remain responsive.\n`;
            next.project = 'Try Python.yaml';
            next.file = 'python-demo.txt';
        } else {
            for (let group = 0; group < 20; group++) {
                for (let item = 0; item < 50; item++) next.workspace.files[`_Benchmarks/Group ${String(group + 1).padStart(2, '0')}/sample-${String(item + 1).padStart(2, '0')}.txt`] = `Sample ${group * 50 + item + 1}`;
            }
            next.workspace.folders.push('_Benchmarks');
            setFileSearch('_Benchmarks');
        }
        library.demo(next);
        preparingDemo.current = false;
        openResource('files');
        setDialog(null);
        setNotice(kind === 'large' ? '10,000-line sample loaded. Restore your workspace from Help.' : kind === 'folders' ? '1,000 sample files added. Restore your workspace from Help.' : 'Slow Python demo loaded. Try typing while the preview runs.');
    }, [state, library.flush, library.demo, library.setError, library.getCurrentState, library.ephemeral, library.busy, openResource]);
    const restoreDemo = useCallback(() => {
        if (previousState.current) {if (previousWasEphemeral.current) library.demo(previousState.current); else library.endDemo(previousState.current); previousState.current = null; setFileSearch(''); setDialog(null); setNotice('Your library is restored.');}
        else void library.load().catch(error => library.setError(String(error)));
    }, [library.endDemo, library.demo, library.load, library.setError]);
    useEffect(() => {
        (window as unknown as {__MAKEPROJECT_LAB__: unknown}).__MAKEPROJECT_LAB__ = {
            getState: () => structuredClone(state),
            getResult: () => result,
            getPending: () => pending,
            getLibraryReady: () => library.ready,
            getDirty: () => library.dirty,
            getLibrarySnapshot: () => library.snapshot,
            save: () => library.save(),
            flushDraft: () => library.flush(),
            loadLibrary: () => library.load(),
            requestClose,
            getHistory: () => library.history,
            historyAction: library.historyAction,
            updateTokens: library.updateTokens,
            checkExternal: library.checkExternal,
            prepareForInstall: library.prepareForInstall,
            menuAction: (action: string) => menuAction(action),
            getCloseAllowed: () => closeAllowed.current,
            restoreState: (next: SavedState) => {library.demo(normalizeState(structuredClone(next))); previousState.current = null; setFileSearch(''); setProjectSearch(''); setOutputPath(''); setResource('files'); setDialog(null);},
            setWorkspace: (workspace: Workspace) => patch({workspace}),
            loadDemo,
            restoreDemo,
            refresh: () => setRefresh(value => value + 1),
            resetSamples: () => {library.demo(structuredClone(DEFAULT_STATE)); previousState.current = null; setFileSearch(''); setProjectSearch(''); setOutputPath('');},
        };
    }, [state, result, pending, patch, loadDemo, restoreDemo, library.ready, library.dirty, library.snapshot, library.save, library.flush, library.load, library.demo, requestClose, library.history, library.historyAction, library.updateTokens, library.checkExternal, library.prepareForInstall]);

    const parentPath = (path: string) => path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '';
    const joinPath = (folder: string, name: string) => folder ? `${folder}/${name}` : name;
    const managementDisabled = library.installFrozen || library.recoveryRequired || !library.ready || !!library.busy || library.ephemeral || readingImport;
    useEffect(() => {if (library.recoveryRequired) {setDialog(null); setPendingImport(null); importInFlight.current = false;}}, [library.recoveryRequired]);
    const newEntry = (type: Dialog, collection: Collection = type === 'new-project' ? 'projects' : 'files', folder = '') => {
        if (managementDisabled) return;
        setEntryContext({collection, folder, node: null});
        setDraftName(type === 'new-project' ? 'Untitled.yaml' : type === 'new-file' ? 'untitled.typ' : 'New folder');
        setNameError(''); setDialog(type);
    };
    const runManagement = async (operation: LibraryOperation, message: string) => {
        const result = await library.manage(operation);
        setOutputPath('');
        setNotice(message);
        return result;
    };
    const completeImport = useCallback(async (operation: ImportOperation, review: ImportReview, location: string, choices: Record<string, ImportChoice>) => {
        if (location !== libraryIdentity) throw new Error('The active library changed. Cancel and import again.');
        await library.manage({...operation, choices}, review.revision);
        setOutputPath('');
        setNotice(operation.collection === 'files' ? 'Imported into File templates.' : 'Imported into Project templates.');
        if (operation.collection === 'files') {setFileSearch(''); openResource('files'); setMediaSource(false);}
        else setProjectSearch('');
        setPendingImport(null);
        setDialog(null);
        importInFlight.current = false;
    }, [library.manage, libraryIdentity, openResource]);
    const beginImport = useCallback(async (prepare: () => ImportOperation | Promise<ImportOperation>) => {
        if (importInFlight.current || managementDisabled || dialog) return;
        importInFlight.current = true;
        setReadingImport(true);
        let awaitingChoice = false;
        try {
            // Capture browser drop handles before DataTransfer becomes protected.
            const operation = await prepare();
            if (operation.kind === 'import_entries' && !operation.entries.length || operation.kind === 'import_paths' && !operation.paths.length) return;
            const review = await library.reviewImport(operation);
            if (review.conflicts.length) {
                awaitingChoice = true;
                setPendingImport({operation, review, location: libraryIdentity});
                setDialog('import-conflicts');
            } else await completeImport(operation, review, libraryIdentity, {});
        } catch (error) {library.setError(String(error));}
        finally {setReadingImport(false); if (!awaitingChoice) importInFlight.current = false;}
    }, [managementDisabled, dialog, library.reviewImport, library.setError, libraryIdentity, completeImport]);
    const importPaths = useCallback((paths: string[], collection: Collection, targetFolder: string) =>
        beginImport(() => ({kind: 'import_paths', paths, collection, targetFolder})), [beginImport]);
    const nativeDrop = useNativeFileDrop(importPaths, !managementDisabled && !dialog, error => library.setError(String(error)));
    const importTransfer = (transfer: DataTransfer, collection: Collection, targetFolder: string) => beginImport(async () => ({
        kind: 'import_entries', collection, targetFolder,
        entries: await readDroppedEntries(transfer, file => uploadAsset(file, library.snapshot?.location?.token || '')),
    }));
    const importSelection = async (input: HTMLInputElement) => {
        const selected = input.files;
        const target = importTarget.current;
        if (!selected?.length || managementDisabled) {input.value = ''; return;}
        try {
            await beginImport(async () => ({kind: 'import_entries', collection: target.collection, targetFolder: target.folder,
                entries: await readSelectedFiles(selected, file => uploadAsset(file, library.snapshot?.location?.token || ''))}));
        } finally {input.value = '';}
    };
    const cancelImport = () => {setPendingImport(null); setDialog(null); importInFlight.current = false;};
    const chooseImport = async (kind: 'files' | 'folder', collection: Collection, folder: string) => {
        if (managementDisabled) return;
        if (isDesktop) {
            try {await importPaths(await chooseImportPaths(kind), collection, folder);}
            catch (error) {library.setError(String(error));}
        } else {
            importTarget.current = {collection, folder};
            (kind === 'files' ? importInput : folderInput).current?.click();
        }
    };
    const treeAction = (collection: Collection, action: TreeAction, node: TreeNode | null) => {
        if (managementDisabled) return;
        const folder = node?.kind === 'folder' ? node.path : parentPath(node?.path || '');
        if (action === 'new-file') {newEntry(collection === 'projects' ? 'new-project' : 'new-file', collection, folder); return;}
        if (action === 'new-folder') {newEntry('new-folder', collection, folder); return;}
        if (action === 'import-files' || action === 'import-folder') {void chooseImport(action === 'import-files' ? 'files' : 'folder', collection, folder); return;}
        if (action === 'generate-file') {if (node?.kind === 'file') openOutput({kind: 'generate', request: currentRequest(), fileTemplate: node.path}); return;}
        if (action === 'export') {if (node) openOutput({kind: 'export', workspace: structuredClone(state.workspace), collection, path: node.path}); return;}
        if (action === 'reveal') {void revealLibraryPath(collection, node?.path || '').catch(error => library.setError(String(error))); return;}
        if (!node) return;
        setEntryContext({collection, folder: parentPath(node.path), node});
        let name = node.path.split('/').at(-1)!;
        if (action === 'duplicate') {
            const dot = node.kind === 'file' ? name.lastIndexOf('.') : -1;
            const stem = dot > 0 ? name.slice(0, dot) : name;
            const extension = dot > 0 ? name.slice(dot) : '';
            const paths = collection === 'projects'
                ? [...Object.keys(state.workspace.projects), ...(state.workspace.projectFolders || [])]
                : [...Object.keys(state.workspace.files), ...Object.keys(state.workspace.binaryFiles || {}), ...state.workspace.folders];
            let count = 1;
            do {name = `${stem} copy${count > 1 ? ` ${count}` : ''}${extension}`; count++;}
            while (paths.some(path => path === joinPath(parentPath(node.path), name) || path.startsWith(`${joinPath(parentPath(node.path), name)}/`)));
        }
        setDraftName(name); setNameError(''); setDialog(action);
    };
    const moveEntry = (collection: Collection, path: string, folder: string) => {
        if (managementDisabled) return;
        const destination = joinPath(folder, path.split('/').at(-1)!);
        if (destination === path) return;
        void runManagement({kind: 'move', collection, path, destination}, `Moved to ${folder || 'the library root'}. Template references updated.`).catch(() => {});
    };
    // Keep the tree's callbacks stable while typing in editors. Its inventory
    // and memoized hierarchy should only rebuild when paths actually change.
    const projectAction = useStableCallback((action: TreeAction, node: TreeNode | null) => treeAction('projects', action, node));
    const fileAction = useStableCallback((action: TreeAction, node: TreeNode | null) => treeAction('files', action, node));
    const moveProject = useStableCallback((source: string, target: string) => moveEntry('projects', source, target));
    const moveFile = useStableCallback((source: string, target: string) => moveEntry('files', source, target));
    const dropProject = useStableCallback((transfer: DataTransfer, target: string) => {void importTransfer(transfer, 'projects', target);});
    const dropFile = useStableCallback((transfer: DataTransfer, target: string) => {void importTransfer(transfer, 'files', target);});
    const createEntry = async (event: React.FormEvent) => {
        event.preventDefault();
        if (managementDisabled) return;
        const name = draftName.trim();
        if (!name || name.split('/').some(part => part === '.' || part === '..' || !part) || /[:\0\r\n\\]/.test(name)) {setNameError('Use a name or a relative folder/name path, without colons.'); return;}
        let destination = joinPath(entryContext.folder, name);
        const {collection, node} = entryContext;
        const projectFile = collection === 'projects' && (dialog === 'new-project' || node?.kind === 'file');
        if (projectFile && !/\.ya?ml$/.test(destination)) destination += '.yaml';
        let operation: LibraryOperation;
        if ((dialog === 'rename' || dialog === 'duplicate') && node) operation = {kind: dialog, collection, path: node.path, destination};
        else if (dialog === 'new-folder') operation = {kind: 'create_folder', collection, destination};
        else operation = {kind: 'create_file', collection, destination, content: projectFile
            ? '# A new project\n- file: README.md\n  content: |\n    # {mp:title}\n    Inline Python: {mp.py: 2 + 3}\n'
            : '// {mp:filename}\n// Project: {mp:title}\n// Inline Python: {mp.py: 2 + 3}\n'};
        try {
            await runManagement(operation, dialog === 'rename' ? 'Renamed. Template references updated.' : dialog === 'duplicate' ? 'Duplicate created.' : 'Created in the library.');
            if (operation.kind === 'create_file' || (operation.kind === 'duplicate' && node?.kind === 'file')) {
                if (collection === 'projects') selectProject({path: destination, name, kind: 'file'});
                else {patch({file: destination}); openResource('files'); setMediaSource(false);}
            }
            if (collection === 'files') setFileSearch(''); else setProjectSearch('');
            setDialog(null);
        } catch (error) {setNameError(error instanceof Error ? error.message : String(error));}
    };
    const deleteEntry = async () => {
        if (managementDisabled || !entryContext.node) return;
        try {
            await runManagement({kind: 'delete', collection: entryContext.collection, path: entryContext.node.path}, 'Removed from the library. Use Undo library change to restore it.');
            setDialog(null);
        } catch (error) {setNameError(error instanceof Error ? error.message : String(error));}
    };
    const jumpToError = (error: PreviewError | undefined = result?.error || result?.warning) => {
        if (!error) return;
        const source = error.template_name;
        const projectSource = source ? [source, `${source}.yaml`, `${source}.yml`].find(path => state.workspace.projects[path] !== undefined) : undefined;
        const projectError = (error as PreviewError & {template_kind?: string}).template_kind === 'project_template';
        if (projectSource && (projectError || !source || state.workspace.files[source] === undefined)) {
            patch({project: projectSource});
            setReveal({path: projectSource, line: error.template_line || error.line || 1});
        } else if (source && state.workspace.files[source] !== undefined) {
            patch({file: source});
            openResource('files');
            setMediaSource(true);
            setFileSearch('');
            setReveal({path: source, line: error.template_line || 1});
            // Repeated clicks may target the same line; refocus after hidden
            // resources have been laid out without replacing their editor.
            requestAnimationFrame(() => requestAnimationFrame(() => focusEditor(`files/${source}`, error.template_line || 1)));
        } else setReveal({path: project, line: error.line || 1});
        setDialog(null);
    };
    const currentRequest = (): PreviewRequest => ({
        revision: revision.current, expectedLocation: library.snapshot?.location?.token || '', yaml, title: state.title, tokens: {...state.tokens},
        files: {...state.workspace.files}, projects: {...state.workspace.projects},
        binaryFiles: {...state.workspace.binaryFiles}, settings: structuredClone(state.settings),
    });
    const openOutput = (selection: OutputSelection) => {
        setOutputSelection(selection);
        setDialog('generate');
    };
    const openGenerate = () => openOutput({kind: 'generate', request: currentRequest()});
    const outputAction = useStableCallback((_action: TreeAction, node: TreeNode | null) => {
        openOutput({kind: 'generate', request: currentRequest(), path: node?.path});
    });
    const menuAction = useStableCallback((action: string) => {
        if (library.installFrozen) return;
        if (action === 'close') {requestClose(); return;}
        const active = document.activeElement as HTMLElement | null;
        const textTarget = active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement || active?.isContentEditable || active?.closest('.monaco-editor');
        if (action === 'library-undo' || action === 'library-redo' || !textTarget && !dialog && !document.querySelector('dialog[open]') && ((action === 'undo' && library.history.undo) || (action === 'redo' && library.history.redo))) {
            if (!dialog && !document.querySelector('dialog[open]') && !readingImport) void library.historyAction(action === 'undo' || action === 'library-undo').catch(() => {});
            return;
        }
        if (['undo', 'redo', 'select-all', 'find', 'suggestions'].includes(action)) {
            if (!library.ready || library.busy || readingImport || library.recoveryRequired) return;
            const modal = document.querySelector('dialog[open]');
            const candidate = editorForMenu();
            const editor = candidate && (!modal || modal.contains(candidate.getDomNode())) ? candidate : null;
            if (editor) {
                editor.focus();
                editor.trigger('menu', action === 'select-all' ? 'editor.action.selectAll' : action === 'find' ? 'actions.find' : action === 'suggestions' ? 'editor.action.triggerSuggest' : action, null);
            } else if (!['find', 'suggestions'].includes(action) && (document.activeElement instanceof HTMLInputElement || document.activeElement instanceof HTMLTextAreaElement || (document.activeElement as HTMLElement)?.isContentEditable)) {
                document.execCommand(action === 'select-all' ? 'selectAll' : action);
            }
            return;
        }
        if (dialog || document.querySelector('dialog[open]') || !library.ready || library.busy || readingImport || library.recoveryRequired) return;
        switch (action) {
            case 'settings': setDialog('settings'); break;
            case 'history': setDialog('history'); break;
            case 'updates': setDialog('updates'); break;
            case 'reload': if (library.dirty) setDialog('reload'); else void library.load(true).catch(() => {}); break;
            case 'help': setDialog('help'); break;
            case 'new-project': newEntry('new-project'); break;
            case 'import-project': void chooseImport('files', 'projects', ''); break;
            case 'save': if (!library.ephemeral) void save(); break;
            case 'export-project': if (project) openOutput({kind: 'export', workspace: structuredClone(state.workspace), collection: 'projects', path: project}); break;
            case 'generate': if (project) openGenerate(); break;
            case 'increase-font': patch({fontSize: Math.min(36, state.fontSize + 1)}); break;
            case 'decrease-font': patch({fontSize: Math.max(8, state.fontSize - 1)}); break;
            case 'reset-layout': patch({layout: {...DEFAULT_STATE.layout}, resourcesCollapsed: false}); break;
            case 'toggle-resources': toggleResources(); break;
            case 'find-template': document.querySelector<HTMLInputElement>('[aria-label="Search project templates"]')?.focus(); break;

        }
    });
    useEffect(() => {
        let disposed = false;
        let unlisten: (() => void) | undefined;
        void onMenuAction(menuAction).then(remove => {if (disposed) remove(); else unlisten = remove;});
        const handler = (event: KeyboardEvent) => {
            // Native menu accelerators already dispatch these commands on macOS.
            if (!(event.metaKey || event.ctrlKey)) return;
            if (isDesktop) {
                if (event.key === '+') {event.preventDefault(); menuAction('increase-font');}
                return;
            }
            const textTargetForEvent = (event: KeyboardEvent) => event.target instanceof HTMLElement && (event.target.matches('input,textarea,[contenteditable=true]') || !!event.target.closest('.monaco-editor'));
            const key = event.key.toLowerCase();
            const action = key === 'r' && event.shiftKey ? 'reload' : key === 'z' && !textTargetForEvent(event) ? event.shiftKey ? 'library-redo' : 'library-undo' : key === ',' ? 'settings' : key === 's' ? event.shiftKey ? 'export-project' : 'save'
                : key === 'n' ? 'new-project' : key === 'o' ? 'import-project' : key === 'enter' ? 'generate'
                : key === 'j' && !event.shiftKey && !event.altKey ? 'toggle-resources' : key === 'p' ? 'find-template' : key === '=' || key === '+' ? 'increase-font' : key === '-' ? 'decrease-font' : null;
            if (action) {event.preventDefault(); menuAction(action);}
        };
        window.addEventListener('keydown', handler);
        return () => {disposed = true; unlisten?.(); window.removeEventListener('keydown', handler);};
    }, [menuAction]);
    useEffect(() => {document.documentElement.style.setProperty('--ui-font-size', `${state.uiFontSize}px`);}, [state.uiFontSize]);
    const blocked = library.installFrozen || library.recoveryRequired || !library.ready || readingImport || ['Importing', 'Reloading', 'Creating', 'Updating library'].includes(library.busy);
    const css = {'--left-width': `${state.layout.left}px`, '--right-width': `${state.layout.right}px`, '--library-width': `${state.layout.library}px`, '--main-ratio': `${state.layout.main}fr`, '--library-ratio': `${100 - state.layout.main}fr`, '--preview-ratio': `${state.layout.preview}fr`, '--output-ratio': `${100 - state.layout.preview}fr`} as CSSProperties;

    return <div className={`app${isDesktop && navigator.platform.startsWith('Mac') ? ' desktop-macos' : ''}`} style={css} data-testid="app">
        <header className="toolbar" data-tauri-drag-region={isDesktop ? 'deep' : undefined}>
            <div className="app-location"><strong>MakeProject</strong><span className="location-divider">/</span><span>{project?.split('/').at(-1)?.replace(/\.ya?ml$/, '')}</span>{library.dirty && !library.ephemeral && <span className="dirty-dot" title="Unsaved template changes" aria-label="Unsaved template changes">●</span>}</div>
            <button className="icon-button" aria-label="Undo library change" title={library.history.undo ? `Undo ${library.history.undo}` : 'Undo library change'} disabled={blocked || !library.history.undo || !!library.busy} onClick={() => void library.historyAction(true).catch(() => {})}><Icon name="undo" /></button>
            <button className="icon-button" aria-label="Redo library change" title={library.history.redo ? `Redo ${library.history.redo}` : 'Redo library change'} disabled={blocked || !library.history.redo || !!library.busy} onClick={() => void library.historyAction(false).catch(() => {})}><Icon name="redo" /></button>
            <button disabled={blocked} className="icon-button" aria-label="Help" title="Help" onClick={() => setDialog('help')}><Icon name="help" /></button>
            <button disabled={blocked} className="icon-button" aria-label="Settings" title="Settings · ⌘," onClick={() => setDialog('settings')}><Icon name="settings" /></button>
            <button className="icon-button" aria-label="Refresh preview" title="Refresh preview" disabled={blocked} onClick={() => setRefresh(value => value + 1)}><Icon name="refresh" size={14} /></button>
            <button className="secondary-button" aria-label="Save templates" title="Save templates · ⌘S" disabled={blocked || !!library.busy || library.ephemeral || !library.dirty} onClick={() => void save()}>{library.busy === 'Saving' ? 'Saving…' : 'Save'}</button>
            <button className="primary-button" disabled={blocked || !!library.busy || !project} onClick={() => void openGenerate()}>Generate project…</button>
        </header>
        {library.externalChanged && <div className="library-error" role="status"><span>Templates changed outside MakeProject. Your open edits are preserved.</span><button disabled={blocked || !!library.busy} onClick={() => library.dirty ? setDialog('reload') : void library.load(true).catch(() => {})}>Reload templates…</button></div>}
        {library.error && <div className="library-error" role="alert"><span>{library.error}</span>{!library.ready && library.location && <button onClick={() => setDialog('settings')}>Locate library…</button>}<button disabled={!!library.busy || readingImport} onClick={() => library.recoveryRequired || !library.ready ? void library.load().catch(error => library.setError(String(error))) : setDialog('reload')}>{library.recoveryRequired ? 'Recover library' : library.ready ? 'Reload saved library…' : 'Retry'}</button><button disabled={library.recoveryRequired} className="icon-button" aria-label="Dismiss library error" onClick={() => library.setError('')}><Icon name="close" size={12} /></button></div>}
        {library.ephemeral && <div className="demo-banner"><span>Temporary demo · changes here are not saved to your library.</span><button onClick={restoreDemo}>Return to library</button></div>}
        <input ref={importInput} hidden type="file" multiple aria-label="Import files" onChange={event => void importSelection(event.currentTarget)} />
        <input ref={folderInput} hidden type="file" multiple {...{webkitdirectory: ''}} aria-label="Import folder" onChange={event => void importSelection(event.currentTarget)} />
        <div className="workspace" inert={blocked || undefined} aria-busy={blocked}>
            <aside className="project-sidebar">
                <div className="section-heading"><span>Project templates</span><button className="icon-button" aria-label="New project template" title="New project template" disabled={managementDisabled} onClick={() => newEntry('new-project')}><Icon name="plus" size={14} /></button></div>
                <Search label="Search project templates" value={projectSearch} onChange={setProjectSearch} />
                <div className="tree-scroll" data-testid="project-tree"><Tree key={libraryIdentity} nodes={projects} selected={project} onSelect={selectProject} label="Project templates" search={projectSearch} initialExpanded={PROJECT_EXPANDED} closedPaths={state.treeState.projects} onClosedChange={closeProjects} collection="projects" disabled={library.recoveryRequired || !library.ready || !!library.busy || readingImport}
                    onAction={library.ephemeral ? undefined : projectAction} onMove={library.ephemeral ? undefined : moveProject}
                    onExternalDrop={library.ephemeral ? undefined : dropProject}
                    externalDragging={nativeDrop.dragging} externalDropTarget={nativeDrop.collection === 'projects' ? nativeDrop.targetFolder : null} /></div>
                {library.ephemeral && <div className="library-caption">Temporary sample library</div>}
            </aside>
            <Splitter label="Project sidebar" value={state.layout.left} onChange={value => layout('left', value)} min={150} max={440} />
            <main className={`main-pane${state.resourcesCollapsed ? ' resources-collapsed' : ''}`}>
                <section className="yaml-pane editor-pane">
                    <div className="editor-heading"><strong>Project YAML</strong><span>{project}</span></div>
                    <div className="editor-host" data-testid="yaml-editor">{library.ready && <Editor key={libraryIdentity} value={yaml} onChange={changeYaml} language="yaml" path={`projects/${project || 'empty.yaml'}`} modelRole={project ? 'source' : 'preview'} readOnly={!project} catalog={catalog} theme={appearance} fontSize={state.fontSize} revealLine={reveal?.path === project ? reveal.line : undefined} onCursorChange={setCursor} ariaLabel="Project YAML editor" />}</div>
                </section>
                {state.resourcesCollapsed ? <div className="resource-divider" /> : <Splitter label="Project and file editors" direction="horizontal" value={state.layout.main} onChange={value => layout('main', value)} min={20} max={78} percentage />}
                <section className="library-pane">
                    <div className="resource-bar">
                        <div className="resource-tabs" role="tablist" aria-label="Template resources">{(['files', 'tokens'] as const).map(item => <button key={item} id={`resource-tab-${item}`} role="tab" aria-selected={resource === item} aria-controls="resource-content" onClick={() => openResource(item)} onKeyDown={event => {
                            if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
                                event.preventDefault();
                                const next = item === 'files' ? 'tokens' : 'files';
                                openResource(next);
                                document.getElementById(`resource-tab-${next}`)?.focus();
                            }
                        }}>{item === 'files' ? 'File templates' : 'Custom tokens'}</button>)}</div>
                        <button className="icon-button panel-toggle" aria-label={state.resourcesCollapsed ? 'Expand resource panel' : 'Minimize resource panel'} aria-expanded={!state.resourcesCollapsed} aria-controls="resource-content" title={`${state.resourcesCollapsed ? 'Expand' : 'Minimize'} resource panel · ⌘J`} onClick={toggleResources}><Icon name="chevron" size={14} style={{transform: `rotate(${state.resourcesCollapsed ? -90 : 90}deg)`}} /></button>
                    </div>
                    <div id="resource-content" className="resource-content" role="tabpanel" aria-labelledby={`resource-tab-${resource}`} hidden={state.resourcesCollapsed} inert={state.resourcesCollapsed || undefined}>
                    {resource === 'files' ? <div className="library-grid">
                        <div className="file-sidebar">
                            <Search label="Search file templates" value={fileSearch} onChange={setFileSearch} />
                            <div className="tree-scroll" data-testid="file-tree"><Tree key={libraryIdentity} nodes={files} selected={file} onSelect={selectFile} label="File templates" search={fileSearch} initialExpanded={FILE_EXPANDED} closedPaths={state.treeState.files} onClosedChange={closeFiles} collection="files" disabled={state.resourcesCollapsed || library.recoveryRequired || !library.ready || !!library.busy || readingImport}
                                onAction={library.ephemeral ? undefined : fileAction} onMove={library.ephemeral ? undefined : moveFile}
                                onExternalDrop={library.ephemeral ? undefined : dropFile}
                                externalDragging={nativeDrop.dragging} externalDropTarget={nativeDrop.collection === 'files' ? nativeDrop.targetFolder : null} /></div>
                            <div className="library-actions"><button className="icon-button" aria-label="New file template" title="New file template" disabled={managementDisabled} onClick={() => newEntry('new-file')}><Icon name="plus" /></button><button className="icon-button" aria-label="New file template folder" title="New folder" disabled={managementDisabled} onClick={() => newEntry('new-folder')}><Icon name="folder" /></button></div>
                        </div>
                        <Splitter label="File library" value={state.layout.library} onChange={value => layout('library', value)} min={140} max={460} />
                        <section className="file-editor editor-pane">
                            <div className="editor-heading"><strong title={file}>{file?.split('/').at(-1) || 'File template'}</strong>{/\.svg$/i.test(file) && binary === undefined ? <button className="text-button" onClick={() => setMediaSource(value => !value)}>{mediaSource ? 'View image' : 'Edit SVG'}</button> : <span>{binary === undefined ? languageFor(file) : mimeFor(file).split('/')[1].toUpperCase()}</span>}</div>
                            {binary !== undefined ? <MediaPreview path={file} asset={binary} expectedLocation={library.snapshot?.location?.token || ''} /> : /\.svg$/i.test(file) && !mediaSource ? <MediaPreview path={file} dataUrl={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(fileText)}`} /> : <div className="editor-host" data-testid="file-editor">{library.ready && <Editor key={libraryIdentity} value={fileText} onChange={changeFile} modelRole={file ? 'source' : 'preview'} readOnly={!file} language={languageFor(file)} path={`files/${file || 'empty.txt'}`} catalog={catalog} theme={appearance} fontSize={state.fontSize} revealLine={reveal?.path === file ? reveal.line : undefined} onCursorChange={setCursor} ariaLabel="File template editor" />}</div>}
                        </section>
                    </div> : <TokenPanel key={libraryIdentity} settings={state.settings} onChange={library.updateTokens} fontSize={state.fontSize} theme={appearance} disabled={blocked}
                        selected={tokenSelection} onSelect={setTokenSelection} search={tokenSearch} onSearch={setTokenSearch}
                        listWidth={state.layout.tokenLibrary} onListWidthChange={value => layout('tokenLibrary', value)} catalog={catalog} hidden={state.resourcesCollapsed} />}
                    </div>
                </section>
            </main>
            <Splitter label="Preview pane" value={state.layout.right} onChange={value => layout('right', value)} min={250} max={700} reverse />
            <aside className="inspector">
                <section className="details"><div className="section-heading">Details</div><div className="detail-fields"><label>Title<input aria-label="Project title" value={state.title} onChange={event => patch({title: event.target.value})} /></label>{(result?.fields || []).filter(field => field.token !== 'title').map(field => <label key={field.token}>{field.label}<input aria-label={field.label} placeholder={field.placeholder || (field.default === undefined || field.default === null ? undefined : String(field.default))} value={state.tokens[field.token] ?? ''} onChange={event => patch({tokens: {...state.tokens, [field.token]: event.target.value}})} /></label>)}</div>{result?.description && <p className="details-description">{result.description}</p>}</section>
                <section className="generated-pane"><div className="section-heading"><span>Generated files</span><span className="muted">{pending ? 'Updating…' : `${generatedFiles.length} files`}</span></div>{(result?.error || result?.warning) && <button className="error-link" onClick={() => jumpToError()} title="Jump to the source of this error">{(result?.error || result?.warning)?.message}<Icon name="arrow-up-right" size={13} /></button>}<div className="tree-scroll" data-testid="generated-tree"><Tree key={`${libraryIdentity}/${project}`} nodes={result?.tree || []} selected={output?.path} onSelect={selectOutput} label="Generated files" disabled={!library.ready || resultProject !== project} closedPaths={state.treeState.preview[project || '']} onClosedChange={closePreview} onAction={outputAction} /></div></section>
                <Splitter label="Generated tree and content" direction="horizontal" value={state.layout.preview} onChange={value => layout('preview', value)} min={20} max={80} percentage />
                <section className="output-pane editor-pane"><div className="editor-heading"><strong title={output?.path}>{output?.name || 'File preview'}</strong><span>Preview</span></div>{output?.dataUrl || output?.asset ? <MediaPreview path={output.name} dataUrl={output.dataUrl} asset={output.asset} expectedLocation={library.snapshot?.location?.token || ''} /> : <div className="editor-host" data-testid="output-editor">{library.ready && <Editor key={libraryIdentity} value={output?.content || (pending ? '' : 'Select a generated file to preview its contents.')} language={languageFor(output?.name || '')} path={`output/${output?.path || 'empty.txt'}`} modelRole="preview" readOnly theme={appearance} fontSize={state.fontSize} ariaLabel="Generated file content" />}</div>}</section>
            </aside>
        </div>
        <footer className="statusbar"><span>{project?.replace(/\.ya?ml$/, '').replaceAll('/', ' / ')}</span><span className="engine-status" title={diagnostics ? "Time spent by the Python template engine" : undefined}>{pending ? 'Building preview…' : result?.error ? 'Preview needs attention' : diagnostics && result ? `Preview ${Math.round(result.elapsed_ms)} ms` : ''}</span><span>Ln {cursor.lineNumber}, Col {cursor.column}</span>{diagnostics && <span className="runtime-label">{isDesktop ? 'Tauri · WebKit' : 'Browser preview'}</span>}<span className="save-status" title={library.draftStatus}>{library.busy ? `${library.busy}…` : library.ephemeral ? 'Temporary demo' : library.dirty ? library.draftStatus === 'Draft recovery saved' ? 'Unsaved changes · draft protected' : 'Unsaved changes' : 'All changes saved'}</span></footer>
        {!library.ready && !library.error && !library.migration && <div className="loading-library" role="status">Opening your library…</div>}
        {library.migration && <MigrationDialog status={library.migration} busy={!!library.busy} error={library.error}
            onMigrate={library.migrateLegacy} onRetry={() => library.load()} onQuit={() => void finishClose()} />}
        {notice && <div className="toast" role="status">{notice}</div>}
        {dialog === 'settings' && <Modal title="Settings" onClose={() => setDialog(null)} className="settings-dialog" resizeStorageKey="makeproject-lab:settings-size" wide>
            <SettingsPanel state={state} theme={appearance} location={library.location || undefined}
                onChooseLibraryDirectory={isDesktop ? () => chooseDirectory('Choose a library folder') : undefined}
                onConfigureLocation={(destination, mode) => {setLocationChange({destination, mode}); setLocationError(''); setDialog('location');}} onChange={patch} libraryRoot={library.snapshot?.root || ''}
                onChooseDirectory={isDesktop ? () => chooseDirectory() : undefined} onChooseInterpreter={isDesktop ? chooseInterpreter : undefined}
                onRevealLibrary={isDesktop ? () => void revealLibraryRoot().catch(error => library.setError(String(error))) : undefined}
                onImport={() => setDialog('import')} onResetLayout={() => patch({layout: {...DEFAULT_STATE.layout}})} disabled={!!library.busy || library.ephemeral || readingImport} />
            <footer className="dialog-footer"><button className="text-button" onClick={() => setDialog('updates')}>Updates…</button><span className="settings-save-status" role="status">{library.busy === 'Saving' ? 'Saving changes…' : library.dirty ? 'Unsaved changes' : 'All changes saved'}</span><button className="secondary-button" disabled={!library.dirty || !!library.busy || library.ephemeral} onClick={() => void save()}>Save changes</button><button className="primary-button" onClick={() => setDialog(null)}>Done</button></footer>
        </Modal>}
        {dialog === 'import-conflicts' && pendingImport && <ImportDialog operation={pendingImport.operation} review={pendingImport.review}
            onCancel={cancelImport} onConfirm={choices => completeImport(pendingImport.operation, pendingImport.review, pendingImport.location, choices)} />}
        {dialog === 'location' && locationChange && <Modal title={locationChange.mode === 'copy' ? 'Copy your library to this folder?' : 'Open this library?'} busy={!!library.busy} onClose={() => setDialog('settings')}>
            <p className="dialog-intro">{locationChange.mode === 'copy' ? 'Copy templates, Python settings, recovery drafts and backups together. Your original folder is kept.' : 'This opens the selected folder’s templates, settings and recovery drafts.'}</p>
            <p className="output-selection">{locationChange.destination}</p>
            {locationChange.mode === 'existing' && library.dirty && <p>Your current edits will be saved in the current library before switching.</p>}
            {locationError && <p className="form-error" role="alert">{locationError}</p>}
            <footer className="dialog-footer"><button className="secondary-button" disabled={!!library.busy} onClick={() => setDialog('settings')}>Cancel</button><button data-autofocus className="primary-button" disabled={!!library.busy} onClick={() => void library.configureLocation(locationChange.destination, locationChange.mode).then(() => {
                setDialog(null); setOutputPath(''); setProjectSearch(''); setFileSearch(''); setNotice('Library location updated.');
            }).catch(error => setLocationError(error instanceof Error ? error.message : String(error)))}>{library.busy ? 'Changing library…' : locationChange.mode === 'copy' ? 'Copy and use folder' : library.dirty ? 'Save and switch' : 'Open library'}</button></footer>
        </Modal>}
        {dialog === 'updates' && <Modal title="Application updates" busy={library.installFrozen} onClose={() => setDialog(null)} wide>
            <UpdatePanel autoCheck blockedReason={library.ephemeral ? 'Return to your library before installing.' : library.busy || readingImport || library.recoveryRequired ? 'Finish the current library operation before installing.' : undefined} onInstall={async () => {setUpdateError(''); setDialog('install-update');}} />
            <footer className="dialog-footer"><button className="secondary-button" onClick={() => setDialog('history')}>What’s new</button><button className="primary-button" onClick={() => setDialog(null)}>Done</button></footer>
        </Modal>}
        {dialog === 'install-update' && <Modal title="Install update and restart?" busy={library.installFrozen} onClose={() => setDialog('updates')}>
            <p>{library.dirty ? 'Your templates or Python settings have unsaved changes. Save them before installing, or discard those changes.' : 'Your current workspace will be preserved before MakeProject restarts.'}</p>
            {updateError && <p className="form-error" role="alert">{updateError}</p>}
            <footer className="dialog-footer">{library.dirty && <button className="secondary-button" disabled={library.installFrozen} onClick={() => void installUpdate(false)}>Discard and install</button>}<button className="secondary-button" disabled={library.installFrozen} onClick={() => setDialog('updates')}>Cancel</button><button data-autofocus className="primary-button" disabled={library.installFrozen} onClick={() => void installUpdate(true)}>{library.installFrozen ? 'Installing…' : library.dirty ? 'Save and install' : 'Install and restart'}</button></footer>
        </Modal>}
        {dialog === 'history' && <Modal title="What’s new" onClose={() => setDialog(null)} className="release-history-dialog" resizeStorageKey="makeproject:history-size" wide><ReleaseHistory /><footer className="dialog-footer"><button className="primary-button" onClick={() => setDialog(null)}>Done</button></footer></Modal>}
        {dialog === 'generate' && outputSelection && <OutputDialog locationToken={library.snapshot?.location?.token || ''} selection={outputSelection} initialDestination={state.defaultDestination || destination} onDestination={setDestination}
            onClose={() => setDialog(null)} onErrorLocation={jumpToError} onComplete={result => {
                setDialog(null); setNotice(`${outputSelection.kind === 'export' ? 'Exported' : 'Generated'} ${result.files?.length || 0} file(s) in ${result.destination}`);
            }} />}
        {dialog === 'import' && <Modal title="Import an older MakeProject library" onClose={() => {if (!library.busy) setDialog(null);}}>
            <p className="dialog-intro">Copy your project templates, file templates, custom tokens, Python settings, appearance, text sizes and default output folder from MakeProject 2.</p><p>Your original library stays in place. The current library and its recovery drafts will be backed up before the copied library replaces them.</p>
            <footer className="dialog-footer"><button className="secondary-button" disabled={!!library.busy} onClick={() => setDialog('settings')}>Cancel</button><button className="primary-button" disabled={!!library.busy} onClick={() => void library.importCopy().then(() => {setDialog(null); setOutputPath(''); setProjectSearch(''); setFileSearch(''); setNotice('Copied your older MakeProject library. The originals are preserved.');}).catch(() => setDialog(null))}>{library.busy === 'Importing' ? 'Copying…' : 'Import copy'}</button></footer>
        </Modal>}
        {dialog === 'close' && <Modal title="Save changes before closing?" onClose={() => {if (!library.busy) setDialog(null);}}>
            <p>Your templates or Python settings have unsaved changes. Save them to your library, or discard those changes.</p>
            <footer className="dialog-footer"><button className="secondary-button" disabled={!!library.busy} onClick={() => void finishClose(true)}>Discard changes</button><button className="secondary-button" disabled={!!library.busy} onClick={() => setDialog(null)}>Cancel</button><button className="primary-button" disabled={!!library.busy} onClick={() => void save().then(saved => {if (saved) void finishClose();})}>Save and close</button></footer>
        </Modal>}
        {dialog === 'reload' && <Modal title="Reload saved templates?" onClose={() => {if (!library.busy) setDialog(null);}}><p>This replaces your current template and Python-setting drafts with the files currently saved in the library.</p><footer className="dialog-footer"><button className="secondary-button" disabled={!!library.busy} onClick={() => setDialog(null)}>Cancel</button><button className="primary-button" disabled={!!library.busy} onClick={() => void library.load(true).then(() => {setDialog(null); setNotice('Reloaded the saved library.');}).catch(error => library.setError(String(error)))}>Discard drafts and reload</button></footer></Modal>}
        {dialog === 'help' && <Modal title="MakeProject help" onClose={() => setDialog(null)} wide>
            <div className="demo-buttons"><button className="secondary-button" onClick={() => setDialog('history')}>What’s new</button><button className="secondary-button" onClick={() => setDialog('updates')}>Check for updates…</button></div>
            <p className="dialog-intro">Create projects from reusable templates, preview their files, and customize shared text or Python tokens.</p><h3 className="help-heading">Start here</h3><ol className="try-list"><li>Choose a project template from the sidebar, or create one with the plus button.</li><li>Edit a template, fill in Details and inspect the generated files.</li><li>Save templates with <strong>⌘S</strong>, then generate the project into a destination folder.</li><li>Close and reopen MakeProject to continue. Unsaved drafts are recovered separately from saved templates.</li></ol>
            <h3 className="help-heading">Editor shortcuts</h3><div className="shortcut-grid"><span>Find / replace</span><kbd>⌘F / ⌥⌘F</kbd><span>Select next match</span><kbd>⌘D</kbd><span>Move line</span><kbd>⌥↑ / ⌥↓</kbd><span>Duplicate line</span><kbd>⇧⌥↑ / ⇧⌥↓</kbd><span>Toggle comment</span><kbd>⌘/</kbd><span>Show suggestions</span><kbd>⌃Space</kbd><span>Multiple cursors</span><kbd>⌥Click</kbd><span>Command palette</span><kbd>F1</kbd></div>
            {diagnostics && <><h3 className="help-heading">Feel the performance</h3><p className="muted">Load a temporary stress sample, then restore your library here. Demo changes are never saved into your library.</p><div className="demo-buttons"><button className="secondary-button" onClick={() => void loadDemo('large')}>10,000-line editor</button><button className="secondary-button" onClick={() => void loadDemo('folders')}>1,000-file library</button><button className="secondary-button" onClick={() => void loadDemo('slow')}>Slow Python preview</button></div>{library.ephemeral && <button className="restore-button" onClick={restoreDemo}><Icon name="refresh" size={14} />Restore previous workspace</button>}</>}
            <p className="prototype-scope">Library management is now available from either tree’s context menu. Rename and move update template references; Finder imports let you overwrite existing files, keep both copies, or cancel. Changes to names and folders are saved immediately, while your text edits keep their separate drafts. Use Undo library change to recover deleted templates or token edits. PDF and image previews include zoom controls; PDFs also include page navigation.</p><footer className="dialog-footer"><button className="primary-button" onClick={() => setDialog(null)}>Done</button></footer>
        </Modal>}
        {(dialog === 'new-file' || dialog === 'new-folder' || dialog === 'new-project' || dialog === 'rename' || dialog === 'duplicate') && <Modal title={dialog === 'rename' ? `Rename ${entryContext.node?.kind === 'folder' ? 'folder' : 'template'}` : dialog === 'duplicate' ? 'Duplicate template' : dialog === 'new-file' ? 'New file template' : dialog === 'new-folder' ? 'New folder' : 'New project template'} onClose={() => {if (!library.busy) setDialog(null);}}>
            <form onSubmit={event => void createEntry(event)}>
                <label className="name-label">Name<input autoFocus data-autofocus data-select-name={entryContext.node?.kind === 'folder' || dialog === 'new-folder' ? 'all' : 'stem'} disabled={!!library.busy} value={draftName} onChange={event => {setDraftName(event.target.value); setNameError('');}} aria-label="Name" /></label>
                <p className="muted">{dialog === 'rename' ? 'Template references follow the new name. Your unsaved text edits stay unsaved.' : dialog === 'duplicate' ? 'The copy includes your current edits. The original template is unchanged.' : <>Use a path such as <code>typst/new-template.typ</code> to place it in a folder.</>}</p>
                <p className="entry-location">In {entryContext.collection === 'projects' ? 'Project templates' : 'File templates'}{entryContext.folder ? ` / ${entryContext.folder}` : ''}</p>
                {nameError && <p className="form-error" role="alert">{nameError}</p>}
                <footer className="dialog-footer"><button type="button" className="secondary-button" disabled={!!library.busy} onClick={() => setDialog(null)}>Cancel</button><button type="submit" className="primary-button" disabled={!!library.busy}>{library.busy ? 'Updating…' : dialog === 'rename' ? 'Rename' : dialog === 'duplicate' ? 'Duplicate' : 'Create'}</button></footer>
            </form>
        </Modal>}
        {dialog === 'move-to' && entryContext.node && <MoveDialog node={entryContext.node} collection={entryContext.collection} folders={entryContext.collection === 'projects' ? state.workspace.projectFolders || [] : state.workspace.folders} busy={!!library.busy} onClose={() => setDialog(null)} onMove={folder => runManagement({kind: 'move', collection: entryContext.collection, path: entryContext.node!.path, destination: joinPath(folder, entryContext.node!.path.split('/').at(-1)!)}, 'Moved. Template references updated.').then(() => {})} />}
        {dialog === 'delete' && entryContext.node && <Modal title={`Delete ${entryContext.node.kind === 'folder' ? 'folder' : 'template'}?`} onClose={() => {if (!library.busy) setDialog(null);}}>
            <p>Delete <strong>{entryContext.node.path}</strong>{entryContext.node.kind === 'folder' ? ' and everything inside it' : ''} from this library?</p>
            <p className="muted">Undo library change restores this item, including its unsaved draft. A recovery copy is also retained in the library’s backups folder.</p>
            {nameError && <p className="form-error" role="alert">{nameError}</p>}
            <footer className="dialog-footer"><button className="secondary-button" disabled={!!library.busy} onClick={() => setDialog(null)}>Cancel</button><button className="danger-button" disabled={!!library.busy} onClick={() => void deleteEntry()}>{library.busy ? 'Deleting…' : 'Delete'}</button></footer>
        </Modal>}
    </div>;
}
