import type {Collection} from './serviceTypes';

export interface DropTarget {
    collection: Collection | null;
    targetFolder: string | null;
}

/** Normalize host coordinates before hit testing against CSS layout pixels. */
export function libraryDropTarget(x: number, y: number, scale = window.devicePixelRatio || 1): DropTarget {
    const element = document.elementFromPoint(x / scale, y / scale);
    if (!element || element.closest('button, input, textarea, select, [role="menu"], [inert], [aria-disabled="true"]')) {
        return {collection: null, targetFolder: null};
    }
    const root = element.closest<HTMLElement>('[data-library-root]');
    const collection = root?.dataset.libraryRoot;
    if (!root || (collection !== 'projects' && collection !== 'files')) return {collection: null, targetFolder: null};
    const row = element.closest<HTMLElement>('[data-path][data-kind]');
    if (!row || !root.contains(row)) return {collection, targetFolder: ''};
    const path = row.dataset.path || '';
    return {collection, targetFolder: row.dataset.kind === 'folder' ? path : path.slice(0, Math.max(0, path.lastIndexOf('/')))};
}
