import {invoke, isTauri} from '@tauri-apps/api/core';
import {listen, type UnlistenFn} from '@tauri-apps/api/event';
import {CURRENT_VERSION} from './releases';

export type UpdatePhase = 'unconfigured' | 'idle' | 'checking' | 'current' | 'available' | 'downloading' | 'ready' | 'installing' | 'restarting' | 'error';
export interface UpdateStatus {
    phase: UpdatePhase;
    configured: boolean;
    currentVersion: string;
    version: string | null;
    notes: string | null;
    publishedAt: string | null;
    downloadedBytes: number;
    totalBytes: number | null;
    message: string | null;
    backupPath: string | null;
}

const browserStatus = (): UpdateStatus => ({
    phase: 'unconfigured', configured: false, currentVersion: CURRENT_VERSION,
    version: null, notes: null, publishedAt: null, downloadedBytes: 0, totalBytes: null,
    message: 'Automatic updates are available in configured desktop builds. This browser preview does not install applications.', backupPath: null,
});

export async function updaterStatus(): Promise<UpdateStatus> {
    return isTauri() ? invoke('updater_status') : browserStatus();
}
export async function updaterCheck(): Promise<UpdateStatus> {
    return isTauri() ? invoke('updater_check') : browserStatus();
}
export async function updaterDownload(): Promise<UpdateStatus> {
    return isTauri() ? invoke('updater_download') : browserStatus();
}
export async function updaterCancel(): Promise<UpdateStatus> {
    return isTauri() ? invoke('updater_cancel') : browserStatus();
}
/** Parent must freeze editing, resolve dirty drafts, drain writes, and flush first. */
export async function updaterInstall(): Promise<void> {
    if (!isTauri()) throw new Error('Application updates can only be installed from the desktop app.');
    await invoke('updater_install');
}
export async function onUpdateStatus(handler: (status: UpdateStatus) => void): Promise<UnlistenFn> {
    return isTauri() ? listen<UpdateStatus>('makeproject://updater', event => handler(event.payload)) : () => {};
}

export interface UpdateController {
    status: typeof updaterStatus;
    check: typeof updaterCheck;
    download: typeof updaterDownload;
    cancel: typeof updaterCancel;
    subscribe: typeof onUpdateStatus;
}
export const updateController: UpdateController = {
    status: updaterStatus, check: updaterCheck, download: updaterDownload, cancel: updaterCancel, subscribe: onUpdateStatus,
};
