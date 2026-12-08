import {useEffect, useRef, useState} from 'react';
import {invoke} from '@tauri-apps/api/core';
import {getCurrentWebview} from '@tauri-apps/api/webview';
import type {UnlistenFn} from '@tauri-apps/api/event';
import {isDesktop} from './bridge';
import type {Collection} from './serviceTypes';
import {libraryDropTarget} from './fileImportTargets';

export {readDroppedEntries, readSelectedFiles} from './fileImportEntries';
export {libraryDropTarget} from './fileImportTargets';

export interface NativeDropState {
    dragging: boolean;
    collection: Collection | null;
    targetFolder: string | null;
}

const NO_DROP: NativeDropState = {dragging: false, collection: null, targetFolder: null};

export function useNativeFileDrop(
    onDrop: (paths: string[], collection: Collection, targetFolder: string) => void,
    enabled = true,
    onError?: (message: string) => void,
): NativeDropState {
    const [state, setState] = useState<NativeDropState>(NO_DROP);
    const callback = useRef(onDrop);
    const enabledRef = useRef(enabled);
    const errorCallback = useRef(onError);
    callback.current = onDrop;
    enabledRef.current = enabled;
    errorCallback.current = onError;
    useEffect(() => {if (!enabled) setState(NO_DROP);}, [enabled]);
    useEffect(() => {
        if (!isDesktop) return;
        let disposed = false;
        let unlisten: UnlistenFn | undefined;
        let active = false;
        const subscribe = async () => {
            const runtime = await invoke<{native_drop_coordinates: 'logical' | 'physical'}>('runtime_info');
            if (disposed) return;
            // Wry 0.58 on macOS forwards NSDraggingInfo points unchanged even
            // though Tauri's shared TypeScript type calls them PhysicalPosition.
            // The host reports this distinction; dividing Retina points again
            // would import into the wrong row or even the wrong library.
            const stop = await getCurrentWebview().onDragDropEvent(({payload}) => {
                if (disposed) return;
                if (payload.type === 'leave' || !enabledRef.current) {
                    active = false;
                    setState(NO_DROP);
                    return;
                }
                if (payload.type === 'enter') active = payload.paths.length > 0;
                if (payload.type === 'drop') active = payload.paths.length > 0;
                if (!active) return;
                const target = libraryDropTarget(payload.position.x, payload.position.y,
                    runtime.native_drop_coordinates === 'logical' ? 1 : window.devicePixelRatio || 1);
                if (payload.type === 'drop') {
                    active = false;
                    setState(NO_DROP);
                    if (target.collection !== null && target.targetFolder !== null) {
                        callback.current(payload.paths, target.collection, target.targetFolder);
                    }
                } else {
                    setState(current => current.dragging && current.collection === target.collection && current.targetFolder === target.targetFolder
                        ? current : {dragging: true, ...target});
                }
            });
            if (disposed) stop(); else unlisten = stop;
        };
        void subscribe().catch(error => {
            if (!disposed) errorCallback.current?.(`Finder drag-and-drop could not be enabled: ${String(error)}`);
        });
        return () => {disposed = true; unlisten?.();};
    }, []);
    return state;
}
