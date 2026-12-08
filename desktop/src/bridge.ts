import {markStartup} from './startupProfile';
import {invoke, isTauri} from '@tauri-apps/api/core';
import {listen, type UnlistenFn} from '@tauri-apps/api/event';
import type {PreviewRequest, PreviewResult} from './types';
import type {Collection, LibraryRequest, ServiceResponse} from './serviceTypes';

export const isDesktop = isTauri();

export async function preview(request: PreviewRequest): Promise<PreviewResult> {
    markStartup('preview-request');
    if (isDesktop) {
        const result = await invoke<PreviewResult>('preview', {request});
        markStartup('preview-response');
        return result;
    }
    const response = await fetch('/api/preview', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(request),
    });
    if (!response.ok) throw new Error('The preview engine is unavailable. Launch the browser demo with Open Browser Preview.command.');
    return response.json();
}

export async function cancelPreview(): Promise<void> {
    if (isDesktop) await invoke('cancel_preview');
    else await fetch('/api/cancel', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
}


export class LibraryError extends Error {
    readonly code?: string;
    readonly line?: number;
    readonly template_name?: string;
    readonly template_kind?: string;
    readonly template_line?: number;

    constructor(error: {message: string; code?: string; line?: number; template_name?: string; template_kind?: string; template_line?: number}) {
        super(error.message);
        this.name = 'LibraryError';
        Object.assign(this, error);
    }
}

async function sendLibraryRequest<T>(request: LibraryRequest): Promise<T> {
    const payload = {...request, version: 1};
    let result: ServiceResponse<T>;
    if (isDesktop) result = await invoke<ServiceResponse<T>>('library_request', {request: payload});
    else {
        const response = await fetch('/api/library', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(payload),
        });
        if (!response.ok) throw new Error('The library service is unavailable. Keep your edits open and try again.');
        result = await response.json();
    }
    if (!result || typeof result.ok !== 'boolean') throw new Error('The library service returned an invalid response.');
    if (!result.ok) throw new LibraryError(result.error);
    return result.data;
}

let libraryQueue: Promise<void> = Promise.resolve();

/** Keep submission order for autosaved drafts and explicit saves in both hosts. */
export function libraryRequest<T>(request: LibraryRequest): Promise<T> {
    const snapshot = structuredClone(request);
    const operation = libraryQueue.then(() => sendLibraryRequest<T>(snapshot));
    libraryQueue = operation.then(() => {}, () => {});
    return operation;
}

export async function chooseDirectory(title?: string): Promise<string | null> {
    return isDesktop ? invoke<string | null>('choose_directory', {title}) : null;
}

export async function chooseInterpreter(): Promise<string | null> {
    return isDesktop ? invoke<string | null>('choose_interpreter') : null;
}

export async function chooseImportPaths(kind: 'files' | 'folder'): Promise<string[]> {
    return isDesktop ? invoke<string[]>('choose_import_paths', {kind}) : [];
}

export async function revealLibraryPath(collection: Collection, path: string): Promise<void> {
    if (!isDesktop) throw new Error('Reveal in Finder is available in the desktop app.');
    await invoke('reveal_library_path', {collection, path});
}

export async function revealLibraryRoot(): Promise<void> {
    if (!isDesktop) throw new Error('Reveal in Finder is available in the desktop app.');
    await invoke('reveal_library_root');
}

const NATIVE_MENU_ACTIONS = [
    'settings', 'history', 'help', 'updates', 'reload', 'library-undo', 'library-redo', 'new-project', 'import-project', 'save',
    'export-project', 'generate', 'close', 'find', 'find-template', 'suggestions',
    'increase-font', 'decrease-font', 'toggle-resources', 'reset-layout', 'undo', 'redo', 'select-all',
] as const;
export type NativeMenuAction = typeof NATIVE_MENU_ACTIONS[number];

/** Native accelerators own these commands on desktop; browser shortcuts are separate. */
export async function onMenuAction(handler: (action: NativeMenuAction) => void): Promise<UnlistenFn> {
    if (!isDesktop) return () => {};
    return listen<{action: NativeMenuAction}>('makeproject-menu', event => {
        if (NATIVE_MENU_ACTIONS.includes(event.payload?.action)) handler(event.payload.action);
    });
}

export async function closeApp(): Promise<void> {
    if (isDesktop) await invoke('close_app');
}

/** Both the titlebar close control and native Quit use the same draft policy. */
export async function onCloseRequested(handler: () => void): Promise<UnlistenFn> {
    if (!isDesktop) return () => {};
    // Rust prevents both window close and native application Quit before this
    // event is emitted. closeApp is the only orderly exit after draft handling.
    return listen('makeproject://close-requested', handler);
}
