import {useSyncExternalStore} from 'react';

let enabled = import.meta.env.VITE_MAKEPROJECT_DIAGNOSTICS === '1'
    || new URLSearchParams(location.search).get('diagnostics') === '1';
const listeners = new Set<() => void>();

export function enableDiagnostics() {
    if (enabled) return;
    enabled = true;
    listeners.forEach(listener => listener());
}

export function useDiagnostics() {
    return useSyncExternalStore(listener => {
        listeners.add(listener);
        return () => {listeners.delete(listener);};
    }, () => enabled);
}
