import {markStartup} from './startupProfile';
import {v4 as randomUUID} from 'uuid';
import {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import type {Dispatch, SetStateAction} from 'react';
import {libraryRequest} from './bridge';
import type {MigrationStatus, LibrarySnapshot, LibraryOperation, ManagementResult, LibraryRequest, LibraryLocationInfo, PythonSettings, ImportOperation, ImportReview} from './serviceTypes';
import {applyLibraryRefactor, syncTokenEditors, resetLibraryEditors} from './Editor';
import {applyTokenHistory, deletedEntry, tokenChanges, type HistoryEntry, type TokenEntry} from './libraryHistory';
import type {PreviewRequest, Workspace} from './types';
import {DEFAULT_STATE, libraryFingerprint, normalizeState, validWorkspace} from './workspaceState';
import type {SavedState} from './workspaceState';

interface DraftSession {
    version: 1;
    state: SavedState;
    baseRevision: string;
    dirty: boolean;
}

/** Serializes persistence independently of the cancellable preview transport. */
export function useLibrary() {
    const [state, commitState] = useState<SavedState>(() => structuredClone(DEFAULT_STATE));
    const stateRef = useRef(state);
    const [snapshot, setSnapshot] = useState<LibrarySnapshot | null>(null);
    const snapshotRef = useRef<LibrarySnapshot | null>(null);
    const expectedRevision = useRef('');
    const [location, setLocation] = useState<LibraryLocationInfo | null>(null);
    const recoveryLocation = useRef<LibraryLocationInfo | null>(null);
    // Tokens belong to the workspace the user actually adopted, never to an
    // unrelated load used to reconcile a failed request from another window.
    const requestLibrary = useCallback(<T,>(request: LibraryRequest): Promise<T> => libraryRequest<T>({
        ...request, expectedLocation: snapshotRef.current?.location?.token ?? recoveryLocation.current?.token ?? '',
    }), []);

    const [ready, setReady] = useState(false);
    const [migration, setMigration] = useState<MigrationStatus | null>(null);
    const [busy, setBusy] = useState('');
    const busyRef = useRef('');
    const [error, setError] = useState('');
    const [draftStatus, setDraftStatus] = useState('Loading library…');
    const [recoveryRequired, setRecoveryRequired] = useState(false);
    const recoveryRequiredRef = useRef(false);
    const [ephemeral, setEphemeral] = useState(false);
    const ephemeralRef = useRef(false);
    const queue = useRef<Promise<unknown>>(Promise.resolve());
    const epoch = useRef(0);
    const initialized = useRef(false);
    const managing = useRef(false);
    const frozen = useRef(false);
    const [installFrozen, setInstallFrozen] = useState(false);
    const undoEntries = useRef<HistoryEntry[]>([]);
    const redoEntries = useRef<HistoryEntry[]>([]);
    const applyingHistory = useRef(false);
    const [history, setHistory] = useState({undo: '', redo: ''});
    const publishHistory = useCallback(() => setHistory({undo: undoEntries.current.at(-1)?.label || '', redo: redoEntries.current.at(-1)?.label || ''}), []);
    const clearHistory = useCallback(() => {undoEntries.current = []; redoEntries.current = []; publishHistory();}, [publishHistory]);
    const pushHistory = useCallback((entry: HistoryEntry) => {
        const previous = undoEntries.current.at(-1);
        if (entry.kind === 'tokens' && entry.group && previous?.kind === 'tokens' && previous.group === entry.group
                && entry.time - previous.time < 1000 && JSON.stringify(previous.after) === JSON.stringify(entry.before)) {
            previous.after = entry.after; previous.time = entry.time;
        } else undoEntries.current = [...undoEntries.current.slice(-31), entry];
        redoEntries.current = []; publishHistory();
    }, [publishHistory]);
    const [externalChanged, setExternalChanged] = useState(false);
    const setState: Dispatch<SetStateAction<SavedState>> = useCallback(update => {
        if (managing.current || frozen.current) return;
        const next = typeof update === 'function' ? update(stateRef.current) : update;
        if (!applyingHistory.current && redoEntries.current.length && (next.workspace !== stateRef.current.workspace || next.settings !== stateRef.current.settings)) {
            redoEntries.current = []; publishHistory();
        }
        stateRef.current = next;
        commitState(next);
    }, [publishHistory]);
    const getCurrentState = useCallback(() => stateRef.current, []);
    const enqueue = useCallback(<T,>(task: () => Promise<T>): Promise<T> => {
        const next = queue.current.then(task, task);
        queue.current = next.catch(() => undefined);
        return next;
    }, []);
    const isDirty = useCallback(() => !!snapshotRef.current
        && libraryFingerprint(stateRef.current) !== libraryFingerprint(snapshotRef.current), []);
    const dirty = useMemo(() => !!snapshot && libraryFingerprint(state) !== libraryFingerprint(snapshot), [state.workspace, state.settings, snapshot]);
    const draftPayload = useCallback((): DraftSession => ({
        version: 1,
        state: stateRef.current,
        baseRevision: expectedRevision.current,
        dirty: isDirty(),
    }), [isDirty]);
    const mutate = useCallback(async <T,>(label: string, task: () => Promise<T>): Promise<T> => {
        if (frozen.current) throw new Error('An update is being installed. Wait for it to finish.');
        if (busyRef.current) throw new Error(`Please wait for ${busyRef.current.toLowerCase()} to finish.`);
        busyRef.current = label;
        setBusy(label);
        setError('');
        try {return await enqueue(task);}
        catch (reason) {setError(String(reason)); throw reason;}
        finally {busyRef.current = ''; setBusy('');}
    }, [enqueue]);
    const adopt = useCallback((next: LibrarySnapshot, restoreDraft = true) => {
        recoveryRequiredRef.current = false;
        setRecoveryRequired(false);
        const previousLocation = snapshotRef.current;
        if (previousLocation && (previousLocation.root !== next.root || previousLocation.location?.token !== next.location?.token)) resetLibraryEditors();
        snapshotRef.current = next;
        setLocation(next.location || null);
        recoveryLocation.current = next.location || null;
        expectedRevision.current = next.revision;
        setSnapshot(next);
        setExternalChanged(false);
        clearHistory();
        const session = next.session as unknown as Partial<DraftSession> | null;
        let restored: SavedState;
        if (restoreDraft && session?.version === 1 && validWorkspace(session.state?.workspace)) {
            restored = normalizeState(session.state!, next.workspace);
            // A clean session carries preferences and selection, never stale disk files.
            if (!session.dirty) restored = normalizeState({...restored, workspace: next.workspace, settings: next.settings});
            else if (session.baseRevision !== next.revision) {
                expectedRevision.current = session.baseRevision || '';
                setError('Files changed on disk while this draft was open. Your draft is recovered. Reload the saved library before replacing those files.');
            }
        } else {
            const sample = !next.imported && next.workspace.projects['Typst/Presentation.yaml'] !== undefined;
            restored = normalizeState({
                ...stateRef.current,
                workspace: next.workspace,
                settings: next.settings,
                ...(previousLocation && previousLocation.root !== next.root ? {treeState: {preview: {}}} : {}),
                ...(sample ? {} : {project: '', file: '', title: '', tokens: {}, projectDetails: {}}),
            });
        }
        setState(restored);
        setDraftStatus(session?.dirty && restoreDraft ? 'Unsaved draft recovered' : 'Draft recovery ready');
    }, [setState, clearHistory]);
    const load = useCallback(async (discardDraft = false) => {
        epoch.current++;
        setError('');
        await mutate('Reloading', async () => {
            markStartup('library-request');
            const status = await requestLibrary<MigrationStatus>({action: 'migration_status'});
            if (status.required) {
                setMigration(status);
                setReady(false);
                setDraftStatus('Choose a library to continue');
                return;
            }
            setMigration(null);
            const next = await requestLibrary<LibrarySnapshot>({action: 'load', seed: DEFAULT_STATE.workspace});
            markStartup('library-response');
            ephemeralRef.current = false;
            setEphemeral(false);
            adopt(next, !discardDraft);
            setReady(true);
            markStartup('library-adopted');
            if (discardDraft) {
                await requestLibrary({action: 'session', state: draftPayload() as unknown as Record<string, unknown>});
            }
        });
    }, [adopt, draftPayload, mutate, requestLibrary]);
    const migrateLegacy = useCallback(async (source: 'lab' | 'pyqt' | 'fresh', fingerprint?: string) => {
        await mutate('Preparing library', async () => {
            const next = await requestLibrary<LibrarySnapshot>({
                action: 'migrate_legacy', source, fingerprint,
                ...(source === 'fresh' ? {seed: DEFAULT_STATE.workspace} : {}),
            });
            epoch.current++;
            ephemeralRef.current = false;
            setEphemeral(false);
            adopt(next);
            if (next.uiPreferences) setState(current => normalizeState({...current, ...next.uiPreferences}));
            setMigration(null);
            setReady(true);
            markStartup('library-adopted');
        });
    }, [adopt, mutate, requestLibrary, setState]);
    useEffect(() => {
        if (initialized.current) return;
        initialized.current = true;
        void load().catch(reason => {
            setError(String(reason)); setDraftStatus('Library unavailable');
            void requestLibrary<LibraryLocationInfo>({action: 'get_location'}).then(info => {
                recoveryLocation.current = info;
                setLocation(info);
            }).catch(() => {});
        });
    }, [load]);
    const flush = useCallback(async () => {
        if (ephemeralRef.current || !snapshotRef.current || frozen.current) return;
        return enqueue(async () => {
            if (ephemeralRef.current || recoveryRequiredRef.current || frozen.current) return;
            const payload = draftPayload();
            await requestLibrary({action: 'session', state: payload as unknown as Record<string, unknown>});
            setDraftStatus('Draft recovery saved');
            return payload.state;
        });
    }, [draftPayload, enqueue, requestLibrary]);
    useEffect(() => {
        if (!ready || ephemeral) return;
        setDraftStatus('Saving recovery draft…');
        const token = epoch.current;
        const timer = setTimeout(() => {
            if (epoch.current !== token) return;
            void flush().catch(reason => {setDraftStatus('Draft recovery failed'); setError(String(reason));});
        }, 350);
        return () => clearTimeout(timer);
    }, [state, ready, ephemeral, flush]);
    const save = useCallback(async () => {
        if (recoveryRequiredRef.current) throw new Error('Recover the library before saving more changes.');
        if (ephemeralRef.current) throw new Error('This is a temporary demo. Return to your library before saving.');
        if (!snapshotRef.current) throw new Error('The library has not finished loading.');
        await mutate('Saving', async () => {
            const submitted = stateRef.current;
            const next = await requestLibrary<LibrarySnapshot>({
                action: 'save', workspace: submitted.workspace,
                expectedRevision: expectedRevision.current, settings: submitted.settings,
            });
            snapshotRef.current = next;
            expectedRevision.current = next.revision;
            setSnapshot(next);
            // Do not replace newer edits made while the save was in flight.
            await requestLibrary({action: 'session', state: draftPayload() as unknown as Record<string, unknown>});
            setDraftStatus('Draft recovery saved');
            setExternalChanged(false);
        });
    }, [draftPayload, mutate, requestLibrary]);
    const importCopy = useCallback(async () => {
        if (ephemeralRef.current) throw new Error('Return to your library before importing.');
        epoch.current++;
        await mutate('Importing', async () => {
            // Preserve any current draft before backing up and replacing the library.
            await requestLibrary({action: 'session', state: draftPayload() as unknown as Record<string, unknown>});
            const next = await requestLibrary<LibrarySnapshot>({action: 'import_production'});
            adopt(next, false);
            if (next.uiPreferences) setState(current => normalizeState({...current, ...next.uiPreferences}));
            await requestLibrary({action: 'session', state: draftPayload() as unknown as Record<string, unknown>});
        });
    }, [adopt, draftPayload, mutate, requestLibrary]);
    const validate = useCallback((workspace: Workspace) => mutate('Creating', () => requestLibrary<Workspace>({action: 'validate', workspace})), [mutate, requestLibrary]);
    const generate = useCallback((request: PreviewRequest, destination: string) => mutate('Generating', () =>
        requestLibrary<{destination: string; files: string[]}>({action: 'generate', request, destination})), [mutate, requestLibrary]);
    const reviewImport = useCallback(async (operation: ImportOperation) => {
        if (ephemeralRef.current || recoveryRequiredRef.current || !snapshotRef.current) {
            throw new Error('Open your library before importing templates.');
        }
        return mutate('Checking import', () => requestLibrary<ImportReview>({
            action: 'review_import', operation, expectedRevision: expectedRevision.current, session: draftPayload(),
        }));
    }, [draftPayload, mutate, requestLibrary]);
    const manage = useCallback(async (operation: LibraryOperation, reviewedRevision?: string) => {
        if (ephemeralRef.current) throw new Error('Return to your library before managing templates.');
        if (recoveryRequiredRef.current) throw new Error('Recover the library before making more changes.');
        if (!snapshotRef.current) throw new Error('The library has not finished loading.');
        return mutate('Updating library', async () => {
            if (reviewedRevision !== undefined && reviewedRevision !== expectedRevision.current) {
                throw new Error('The library changed after import review. Cancel and import again to review the current files.');
            }
            managing.current = true;
            try {
                const managementId = randomUUID();
                const submitted = {...draftPayload(), managementId};
                const deletion = operation.kind === 'delete' ? deletedEntry(operation.collection, operation.path, snapshotRef.current!.workspace, submitted.state) : null;
                const beforeRevision = expectedRevision.current;
                let result: ManagementResult;
                try {
                    result = await requestLibrary<ManagementResult>({
                        action: 'manage', operation, expectedRevision: beforeRevision, session: submitted,
                    });
                } catch (failure) {
                    // A write can finish even when its response is lost. Resolve
                    // that ambiguity before queued autosaves can write old paths
                    // over the transaction's newer, correctly refactored session.
                    let recovered: LibrarySnapshot;
                    try {recovered = await requestLibrary<LibrarySnapshot>({action: 'load'});}
                    catch {
                        recoveryRequiredRef.current = true;
                        setRecoveryRequired(true);
                        setDraftStatus('Recovery paused until the library can be checked');
                        throw new Error(`The operation could not be confirmed. Recover the library before continuing. ${String(failure)}`);
                    }
                    const session = recovered.session as unknown as DraftSession & {completedManagementId?: string} | null;
                    if (session?.completedManagementId !== managementId || session.baseRevision !== recovered.revision) throw failure;
                    result = {
                        snapshot: recovered, session,
                        pathMoves: operation.kind === 'rename' || operation.kind === 'move'
                            ? [{collection: operation.collection, from: operation.path, to: operation.destination}] : [],
                        historyModes: (session as DraftSession & {completedHistoryModes?: Record<string, number>}).completedHistoryModes,
                        deletedPaths: operation.kind === 'delete' ? [{collection: operation.collection, path: operation.path}] : [],
                    };
                }
                // Refactor the existing models before React changes their paths, so
                // editor selection, view state and undo history follow the files.
                try {applyLibraryRefactor(result);}
                catch {
                    // A UI model problem must never roll back the frontend's
                    // durable revision or overwrite the newer recovery session.
                    setError('The library was updated, but an editor view could not be retained. Reopen that template to refresh its editor.');
                }
                snapshotRef.current = result.snapshot;
                expectedRevision.current = result.snapshot.revision;
                setSnapshot(result.snapshot);
                const next = normalizeState(result.session.state);
                stateRef.current = next;
                commitState(next);
                setDraftStatus('Draft recovery saved');
                setExternalChanged(false);
                if (!applyingHistory.current) {
                    if (deletion) pushHistory({...deletion, modes: result.historyModes});
                    else {redoEntries.current = []; publishHistory();}
                }
                return result;
            } finally {managing.current = false;}
        });
    }, [draftPayload, mutate, requestLibrary, pushHistory, publishHistory]);
    const updateTokens = useCallback((settings: PythonSettings) => {
        if (frozen.current || managing.current || recoveryRequiredRef.current) return;
        const before = stateRef.current.settings.custom_tokens;
        const after = settings.custom_tokens;
        const keys = tokenChanges(before, after);
        if (!keys.length) return;
        const added = keys.filter(key => !Object.hasOwn(before, key));
        const removed = keys.filter(key => !Object.hasOwn(after, key));
        const label = added.length && removed.length ? 'Rename token' : added.length ? `Add token ${added[0]}` : removed.length ? `Delete token ${removed[0]}` : `Edit token ${keys[0]}`;
        const partial = (tokens: TokenEntry['before']) => Object.fromEntries(keys.filter(key => Object.hasOwn(tokens, key)).map(key => [key, structuredClone(tokens[key])]));
        const entry: TokenEntry = {kind: 'tokens', label, before: partial(before), after: partial(after), group: !added.length && !removed.length ? keys.sort().join('/') : '', time: Date.now()};
        setState(current => ({...current, settings: {...current.settings, custom_tokens: after}}));
        pushHistory(entry);
    }, [setState, pushHistory]);
    const historyAction = useCallback(async (undo: boolean) => {
        if (frozen.current || managing.current || busyRef.current || recoveryRequiredRef.current || ephemeralRef.current) return;
        const source = undo ? undoEntries.current : redoEntries.current;
        const entry = source.at(-1);
        if (!entry) return;
        applyingHistory.current = true;
        let inverse = entry;
        try {
            if (entry.kind === 'tokens') {
                const custom_tokens = applyTokenHistory(entry, stateRef.current.settings.custom_tokens, undo);
                syncTokenEditors(stateRef.current.settings.custom_tokens, custom_tokens);
                setState(current => ({...current, settings: {...current.settings, custom_tokens}}));
            } else if (undo) {
                await manage({...entry, kind: 'restore_deleted'});
            } else {
                inverse = deletedEntry(entry.collection, entry.path, snapshotRef.current!.workspace, stateRef.current);
                const result = await manage({kind: 'delete', collection: entry.collection, path: entry.path});
                inverse.modes = result.historyModes;
            }
            source.pop();
            (undo ? redoEntries.current : undoEntries.current).push(inverse);
            publishHistory();
        } catch (reason) {setError(String(reason)); throw reason;}
        finally {applyingHistory.current = false;}
    }, [manage, flush, setState, publishHistory]);
    const checkExternal = useCallback(async () => {
        if (!snapshotRef.current || ephemeralRef.current || frozen.current || busyRef.current || recoveryRequiredRef.current) return;
        const identity = snapshotRef.current.location?.token;
        const expected = expectedRevision.current;
        try {
            const current = await requestLibrary<{revision: string; location: LibraryLocationInfo}>({action: 'revision'});
            if (snapshotRef.current?.location?.token !== identity || expectedRevision.current !== expected || busyRef.current) return;
            setExternalChanged(current.revision !== expected || current.location?.token !== identity);
        } catch (reason) {if (snapshotRef.current?.location?.token === identity) setError(String(reason));}
    }, [requestLibrary]);
    useEffect(() => {
        const visible = () => {if (!document.hidden) void checkExternal();};
        window.addEventListener('focus', visible);
        document.addEventListener('visibilitychange', visible);
        return () => {window.removeEventListener('focus', visible); document.removeEventListener('visibilitychange', visible);};
    }, [checkExternal]);
    const prepareForInstall = useCallback(async (saveChanges: boolean) => {
        if (frozen.current || busyRef.current || managing.current || recoveryRequiredRef.current || ephemeralRef.current || !snapshotRef.current) throw new Error('Finish the current operation before installing an update.');
        frozen.current = true; setInstallFrozen(true); epoch.current++;
        const resume = () => {frozen.current = false; setInstallFrozen(false);};
        try {
            await enqueue(async () => {
                const current = stateRef.current;
                if (isDirty() && saveChanges) {
                    const next = await requestLibrary<LibrarySnapshot>({action: 'save', workspace: current.workspace, settings: current.settings, expectedRevision: expectedRevision.current});
                    snapshotRef.current = next; expectedRevision.current = next.revision; setSnapshot(next);
                } else if (isDirty()) {
                    const next = normalizeState({...current, workspace: snapshotRef.current!.workspace, settings: snapshotRef.current!.settings});
                    stateRef.current = next; commitState(next);
                }
                await requestLibrary({action: 'session', state: draftPayload() as unknown as Record<string, unknown>});
                setDraftStatus('Draft recovery saved');
            });
            return resume;
        } catch (reason) {resume(); throw reason;}
    }, [enqueue, requestLibrary, draftPayload, isDirty]);
    const configureLocation = useCallback(async (destination: string, mode: 'copy' | 'existing') => {
        if (ephemeralRef.current) throw new Error('Return to your library before changing its location.');
        if (recoveryRequiredRef.current) throw new Error('Recover the library before changing its location.');
        return mutate('Changing library', async () => {
            managing.current = true;
            try {
                // Opening another library must not abandon the current edits.
                // Save within this serialized operation so no edit can slip in
                // between the explicit Save-and-switch and the activation.
                if (mode === 'existing' && snapshotRef.current && isDirty()) {
                    const saved = await requestLibrary<LibrarySnapshot>({
                        action: 'save', workspace: stateRef.current.workspace,
                        settings: stateRef.current.settings, expectedRevision: expectedRevision.current,
                    });
                    snapshotRef.current = saved;
                    expectedRevision.current = saved.revision;
                    setSnapshot(saved);
                }
                const operationId = randomUUID();
                const previousLocationToken = snapshotRef.current?.location?.token ?? recoveryLocation.current?.token ?? '';
                let next: LibrarySnapshot;
                try {
                    next = await requestLibrary<LibrarySnapshot>({
                        action: 'configure_location', destination, mode, operationId,
                        ...(snapshotRef.current ? {expectedRevision: expectedRevision.current, session: draftPayload()} : {}),
                    });
                } catch (failure) {
                    // A lost reply can follow the final durable switch. Adopt
                    // only this operation, not another window's chosen library.
                    let recovered: LibrarySnapshot;
                    try {recovered = await requestLibrary<LibrarySnapshot>({action: 'load'});}
                    catch {
                        recoveryRequiredRef.current = !!snapshotRef.current;
                        setRecoveryRequired(!!snapshotRef.current);
                        throw failure;
                    }
                    const session = recovered.session as {completedLocationId?: string; baseRevision?: string} | null;
                    if (session?.completedLocationId !== operationId || !recovered.location?.token || recovered.location.token === previousLocationToken) throw failure;
                    next = recovered;
                }
                epoch.current++;
                managing.current = false;
                adopt(next);
                setReady(true);
                return next;
            } finally {managing.current = false;}
        });
    }, [adopt, draftPayload, isDirty, mutate, requestLibrary]);
    const discard = useCallback(async () => {
        const original = snapshotRef.current;
        if (!original) return;
        epoch.current++;
        clearHistory();
        setState(current => ({...current, workspace: structuredClone(original.workspace), settings: structuredClone(original.settings)}));
        expectedRevision.current = original.revision;
        await flush();
    }, [flush, setState, clearHistory]);
    const demo = useCallback((next: SavedState) => {
        epoch.current++;
        ephemeralRef.current = true;
        setEphemeral(true);
        clearHistory();
        setState(normalizeState(next));
        setReady(true);
        setDraftStatus('Temporary demo · not saved');
    }, [setState, clearHistory]);
    const endDemo = useCallback((next?: SavedState) => {
        epoch.current++;
        ephemeralRef.current = false;
        setEphemeral(false);
        if (next) setState(next);
    }, [setState]);
    return {
        state, setState, snapshot, history, historyAction, updateTokens, externalChanged, checkExternal, installFrozen, prepareForInstall, location, ready, migration, migrateLegacy, busy, error, setError, draftStatus, dirty, ephemeral, recoveryRequired,
        save, flush, load, configureLocation, discard, importCopy, validate, generate, manage, reviewImport, demo, endDemo, isDirty, getCurrentState,
    };
}
