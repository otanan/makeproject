import type {Collection, PythonSettings} from './serviceTypes';
import type {SavedState} from './workspaceState';
import type {Workspace} from './types';

export interface DeletedEntry {
    kind: 'delete';
    label: string;
    collection: Collection;
    path: string;
    saved: Workspace;
    draft: Workspace;
    projectDetails: SavedState['projectDetails'];
    treeState: SavedState['treeState'];
    selection: string;
    modes?: Record<string, number>;
}
export interface TokenEntry {
    kind: 'tokens';
    label: string;
    before: PythonSettings['custom_tokens'];
    after: PythonSettings['custom_tokens'];
    group: string;
    time: number;
}
export type HistoryEntry = DeletedEntry | TokenEntry;
export const within = (name: string, path: string) => name === path || name.startsWith(`${path}/`);

export function deletedEntry(collection: Collection, path: string, saved: Workspace, state: SavedState): DeletedEntry {
    const fragment = (workspace: Workspace): Workspace => ({
        projects: collection === 'projects' ? Object.fromEntries(Object.entries(workspace.projects).filter(([name]) => within(name, path))) : {},
        files: collection === 'files' ? Object.fromEntries(Object.entries(workspace.files).filter(([name]) => within(name, path))) : {},
        binaryFiles: collection === 'files' ? Object.fromEntries(Object.entries(workspace.binaryFiles || {}).filter(([name]) => within(name, path))) : {},
        folders: collection === 'files' ? workspace.folders.filter(name => within(name, path)) : [],
        projectFolders: collection === 'projects' ? (workspace.projectFolders || []).filter(name => within(name, path)) : [],
    });
    const projectDetails = {...state.projectDetails, [state.project]: {title: state.title, tokens: state.tokens}};
    return structuredClone({kind: 'delete', label: `Delete ${path.split('/').at(-1)}`, collection, path,
        saved: fragment(saved), draft: fragment(state.workspace),
        projectDetails: Object.fromEntries(Object.entries(projectDetails).filter(([name]) => within(name, path))),
        treeState: state.treeState, selection: collection === 'projects' ? state.project : state.file});
}

export function tokenChanges(before: TokenEntry['before'], after: TokenEntry['after']): string[] {
    return [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(key => JSON.stringify(before[key]) !== JSON.stringify(after[key]));
}

export function applyTokenHistory(entry: TokenEntry, current: TokenEntry['before'], undo: boolean): TokenEntry['before'] {
    const from = undo ? entry.after : entry.before;
    const to = undo ? entry.before : entry.after;
    const result = {...current};
    for (const key of tokenChanges(entry.before, entry.after)) {
        if (JSON.stringify(current[key]) !== JSON.stringify(from[key])) throw new Error(`Token “${key}” changed since this action. Its newer value has been kept.`);
        if (Object.hasOwn(to, key)) result[key] = structuredClone(to[key]); else delete result[key];
    }
    return result;
}
