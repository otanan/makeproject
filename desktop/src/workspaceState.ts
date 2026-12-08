import {INITIAL_WORKSPACE} from './fixtures';
import type {Workspace, BinaryValue} from './types';
import type {PythonSettings} from './serviceTypes';

export type Appearance = 'system' | 'light' | 'dark';
export interface Layout {left: number; right: number; library: number; tokenLibrary: number; main: number; preview: number;}
export interface ProjectDetails {title: string; tokens: Record<string, string>;}
export interface TreeState {projects?: string[]; files?: string[]; preview: Record<string, string[]>;}
export interface SavedState {
    workspace: Workspace;
    project: string;
    file: string;
    title: string;
    tokens: Record<string, string>;
    projectDetails: Record<string, ProjectDetails>;
    treeState: TreeState;
    appearance: Appearance;
    fontSize: number;
    uiFontSize: number;
    defaultDestination: string;
    layout: Layout;
    resourcesCollapsed: boolean;
    settings: PythonSettings;
}

export const DEFAULT_SETTINGS: PythonSettings = {
    python_preamble: '',
    python_interpreter: '',
    custom_tokens: {},
};

export const DEFAULT_STATE: SavedState = {
    workspace: INITIAL_WORKSPACE,
    project: 'Typst/Presentation.yaml',
    file: 'typst/presentation.typ',
    title: 'Geometry & Topology',
    tokens: {subtitle: 'A few connected ideas', venue: 'Conference', talk_date: '2026-12-31', author: 'Your name'},
    projectDetails: {},
    treeState: {preview: {}},
    appearance: 'system',
    fontSize: 12,
    uiFontSize: 12,
    defaultDestination: '',
    resourcesCollapsed: false,
    layout: {left: 210, right: 350, library: 215, tokenLibrary: 250, main: 47, preview: 52},
    settings: DEFAULT_SETTINGS,
};

function stringRecord(value: unknown): value is Record<string, string> {
    return !!value && typeof value === 'object' && !Array.isArray(value)
        && Object.values(value).every(item => typeof item === 'string');
}

function binaryRecord(value: unknown): value is Record<string, BinaryValue> {
    return !!value && typeof value === 'object' && !Array.isArray(value) && Object.values(value).every(item =>
        typeof item === 'string' || item && typeof item === 'object' && typeof item.assetId === 'string' && Number.isSafeInteger(item.size) && item.size >= 0);
}

export function validWorkspace(value: unknown): value is Workspace {
    if (!value || typeof value !== 'object') return false;
    const item = value as Workspace;
    return stringRecord(item.projects) && stringRecord(item.files)
        && Array.isArray(item.folders) && item.folders.every(value => typeof value === 'string')
        && (item.binaryFiles === undefined || binaryRecord(item.binaryFiles))
        && (item.projectFolders === undefined || Array.isArray(item.projectFolders) && item.projectFolders.every(value => typeof value === 'string'));
}

export function normalizeState(value: Partial<SavedState>, workspace = DEFAULT_STATE.workspace): SavedState {
    const state = {...structuredClone(DEFAULT_STATE), ...value};
    state.workspace = validWorkspace(value.workspace) ? value.workspace : workspace;
    state.resourcesCollapsed = value.resourcesCollapsed === true;
    state.layout = {...DEFAULT_STATE.layout};
    for (const key of Object.keys(DEFAULT_STATE.layout) as (keyof Layout)[]) {
        const setting = value.layout?.[key];
        if (typeof setting === 'number' && Number.isFinite(setting) && setting > 0) state.layout[key] = setting;
    }
    state.settings = structuredClone(DEFAULT_SETTINGS);
    if (typeof value.settings?.python_preamble === 'string') state.settings.python_preamble = value.settings.python_preamble;
    if (typeof value.settings?.python_interpreter === 'string') state.settings.python_interpreter = value.settings.python_interpreter;
    const definitions = value.settings?.custom_tokens;
    if (definitions && typeof definitions === 'object' && !Array.isArray(definitions)) {
        for (const [name, token] of Object.entries(definitions)) {
            if (typeof token === 'string' || token && typeof token.value === 'string' && ['text', 'python'].includes(token.type)) state.settings.custom_tokens[name] = token;
        }
    }
    state.title = typeof value.title === 'string' ? value.title : '';
    state.tokens = stringRecord(value.tokens) ? value.tokens : {};
    state.projectDetails = {};
    state.treeState = {preview: {}};
    const paths = (items: unknown): items is string[] => Array.isArray(items) && items.every(item => typeof item === 'string');
    for (const collection of ['projects', 'files'] as const) {
        const items = value.treeState?.[collection];
        if (paths(items)) state.treeState[collection] = [...new Set(items)];
    }
    const preview = value.treeState?.preview;
    if (preview && typeof preview === 'object' && !Array.isArray(preview)) {
        for (const [project, items] of Object.entries(preview)) {
            if (paths(items)) state.treeState.preview[project] = [...new Set(items)];
        }
    }
    if (value.projectDetails && typeof value.projectDetails === 'object') {
        for (const [name, details] of Object.entries(value.projectDetails)) {
            if (details && typeof details.title === 'string' && stringRecord(details.tokens)) state.projectDetails[name] = details;
        }
    }
    state.appearance = ['system', 'light', 'dark'].includes(state.appearance) ? state.appearance : 'system';
    state.fontSize = Math.max(8, Math.min(36, Number(state.fontSize) || 12));
    state.uiFontSize = Math.max(8, Math.min(36, Number(state.uiFontSize) || 12));
    state.defaultDestination = typeof value.defaultDestination === 'string' ? value.defaultDestination : '';
    state.project = state.workspace.projects[state.project] !== undefined ? state.project : Object.keys(state.workspace.projects)[0] || '';
    state.file = state.workspace.files[state.file] !== undefined || state.workspace.binaryFiles?.[state.file] !== undefined
        ? state.file : Object.keys(state.workspace.files)[0] || Object.keys(state.workspace.binaryFiles || {})[0] || '';
    return state;
}

export function libraryFingerprint(state: Pick<SavedState, 'workspace' | 'settings'>): string {
    const stable = (value: unknown): unknown => {
        if (Array.isArray(value)) return [...value].sort();
        if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b)).map(([key, item]) => [key, stable(item)]));
        return value;
    };
    // Folder ordering and object insertion order are not document changes.
    const folders = (explicit: string[], paths: string[]) => {
        const all = new Set(explicit);
        for (const path of [...explicit, ...paths]) {
            const parts = path.split('/');
            for (let i = 1; i < parts.length; i++) all.add(parts.slice(0, i).join('/'));
        }
        return [...all].sort();
    };
    const workspace = {
        ...state.workspace,
        binaryFiles: state.workspace.binaryFiles || {},
        folders: folders(state.workspace.folders, [...Object.keys(state.workspace.files), ...Object.keys(state.workspace.binaryFiles || {})]),
        projectFolders: folders(state.workspace.projectFolders || [], Object.keys(state.workspace.projects)),
    };
    return JSON.stringify(stable({workspace, settings: state.settings}));
}
