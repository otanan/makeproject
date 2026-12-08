// Test-only entry point: this is never included by the application's Vite build.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {UpdatePanel} from '../../src/UpdatePanel';
import type {UpdateController, UpdateStatus} from '../../src/updaterBridge';
import '../../src/styles.css';

const params = new URLSearchParams(location.search);
let status: UpdateStatus = {
    phase: (params.get('phase') || 'idle') as UpdateStatus['phase'],
    configured: params.get('phase') !== 'unconfigured', currentVersion: '3.0.0',
    version: null, notes: null, publishedAt: null, downloadedBytes: 0, totalBytes: null,
    message: params.get('phase') === 'unconfigured' ? 'No public update channel is configured in this build.' : null,
    backupPath: null,
};
const listeners = new Set<(value: UpdateStatus) => void>();
const calls: string[] = [];
const pending = new Map<string, {resolve: (value: UpdateStatus) => void; reject: (error: Error) => void}>();
function emit(patch: Partial<UpdateStatus>) {
    status = {...status, ...patch};
    for (const listener of listeners) listener(status);
    return status;
}
function request(name: 'check' | 'download') {
    calls.push(name);
    emit({phase: name === 'check' ? 'checking' : 'downloading'});
    return new Promise<UpdateStatus>((resolve, reject) => pending.set(name, {resolve, reject}));
}
const controller: UpdateController = {
    status: async () => status,
    subscribe: async handler => {listeners.add(handler); return () => {listeners.delete(handler);};},
    check: () => request('check'),
    download: () => request('download'),
    cancel: async () => {calls.push('cancel'); return emit({phase: status.version ? 'available' : 'idle', message: 'Cancelled.'});},
};
(window as any).updaterFixture = {
    emit, calls,
    resolve: (name: string, patch: Partial<UpdateStatus>, late = false) => {
        const value = {...status, ...patch};
        if (!late) emit(patch);
        pending.get(name)?.resolve(value); pending.delete(name);
    },
    reject: (name: string, message: string) => {
        emit({phase: 'error'}); pending.get(name)?.reject(new Error(message)); pending.delete(name);
    },
};
document.documentElement.dataset.theme = 'dark';
document.body.style.cssText = 'display:block; padding:32px; overflow:auto;';
createRoot(document.getElementById('root')!).render(<div style={{maxWidth: 650, margin: 'auto'}}>
    <UpdatePanel controller={controller} autoCheck={params.has('autoCheck')}
        blockedReason={params.get('blocked') || undefined} onInstall={async () => {
            calls.push('install');
            if (params.has('failInstall')) throw new Error('Could not save the last edit. Installation was not started.');
        }} />
</div>);
