import type {BinaryAsset, BinaryValue, PreviewError, PreviewRequest, Workspace} from './types';
import type {SavedState} from './workspaceState';

export type Collection = 'projects' | 'files';

export interface DraftSession {
    version: 1;
    state: SavedState;
    baseRevision: string;
    dirty: boolean;
}

export type ImportEntry =
    | {path: string; kind: 'folder'}
    | {path: string; kind: 'file'; data: string}
    | {path: string; kind: 'file'; asset: BinaryAsset};

export type LibraryOperation =
    | {kind: 'rename' | 'move' | 'duplicate'; collection: Collection; path: string; destination: string}
    | {kind: 'restore_deleted'; collection: Collection; path: string; saved: Workspace; draft: Workspace; projectDetails: SavedState['projectDetails']; treeState: SavedState['treeState']; selection: string; modes?: Record<string, number>}
    | {kind: 'delete'; collection: Collection; path: string}
    | {kind: 'create_folder'; collection: Collection; destination: string}
    | {kind: 'create_file'; collection: Collection; destination: string; content: string}
    | {kind: 'import_paths'; collection: Collection; targetFolder: string; paths: string[]; choices?: Record<string, ImportChoice>}
    | {kind: 'import_entries'; collection: Collection; targetFolder: string; entries: ImportEntry[]; choices?: Record<string, ImportChoice>};

export type ImportChoice = 'overwrite' | 'keep-both';
export type ImportOperation = Extract<LibraryOperation, {kind: 'import_paths' | 'import_entries'}>;
export interface ImportReview {
    revision: string;
    conflicts: {path: string; existingPath?: string; existingKind: 'file' | 'folder'; incomingKind: 'file' | 'folder'; canOverwrite: boolean; incomingDuplicate?: boolean}[];
}

export interface ManagementResult {
    snapshot: LibrarySnapshot;
    session: DraftSession;
    pathMoves: {collection: Collection; from: string; to: string}[];
    deletedPaths: {collection: Collection; path: string}[];
    importedPaths?: string[];
    overwrittenPaths?: string[];
    historyModes?: Record<string, number>;
}

export interface CustomToken {
    type: 'text' | 'python';
    value: string;
}

export interface PythonSettings {
    python_preamble: string;
    python_interpreter: string;
    custom_tokens: Record<string, string | CustomToken>;
}

export interface LibraryLocationInfo {
    available?: boolean;
    root: string;
    defaultRoot: string;
    configured: string;
    token: string;
}

export interface LibrarySnapshot {
    uiPreferences?: Pick<SavedState, 'appearance' | 'fontSize' | 'uiFontSize' | 'defaultDestination'>;
    location?: LibraryLocationInfo;
    workspace: Workspace;
    revision: string;
    session: Record<string, unknown> | null;
    settings: PythonSettings;
    root: string;
    imported: boolean;
}

export interface MigrationCandidate {
    id: 'lab' | 'pyqt';
    label: string;
    paths: Record<string, string>;
    projects: number;
    files: number;
    tokens: number;
    fingerprint: string;
    error?: string;
    warnings: string[];
}

export interface MigrationStatus {
    required: boolean;
    destination: string;
    recommended?: 'lab' | 'pyqt';
    candidates: MigrationCandidate[];
}

export type LibraryRequest = (
    | {action: 'get_location'}
    | {action: 'migration_status'}
    | {action: 'migrate_legacy'; source: 'lab' | 'pyqt' | 'fresh'; fingerprint?: string; seed?: Workspace}
    | {action: 'revision'}
    | {action: 'asset_upload_start'; size: number}
    | {action: 'asset_upload_chunk'; uploadId: string; offset: number; data: string}
    | {action: 'asset_upload_finish' | 'asset_upload_cancel'; uploadId: string}
    | {action: 'prepare_update' | 'resume_update'}
    | {action: 'media_preview'; asset: BinaryValue; name: string; page?: number; maxEdge?: number}
    | {action: 'resolve_library_path'; collection: Collection | 'root'; path?: string}
    | {action: 'configure_location'; destination: string; mode: 'copy' | 'existing'; expectedRevision?: string; session?: DraftSession; operationId: string}
    | {action: 'load'; seed?: Workspace}
    | {action: 'validate'; workspace: Workspace}
    | {action: 'save'; workspace: Workspace; expectedRevision: string; settings?: PythonSettings}
    | {action: 'session'; state: Record<string, unknown>}
    | {action: 'import_production'}
    | {action: 'review_import'; expectedRevision: string; session: DraftSession; operation: ImportOperation}
    | {action: 'manage'; expectedRevision: string; session: DraftSession; operation: LibraryOperation}
    | {action: 'generation_start'; request: PreviewRequest; destination: string; selectedPath?: string; fileTemplate?: {path: string; outputName: string}}
    | {action: 'export_start'; workspace: Workspace; collection: Collection; path: string; destination: string}
    | {action: 'output_status' | 'output_cancel'; jobId: string}
    | {action: 'output_commit'; jobId: string; choices: Record<string, OutputChoice>}
    | {action: 'generate'; request: PreviewRequest; destination: string}
) & {expectedLocation?: string};

export type OutputChoice = 'overwrite' | 'skip' | 'keep-both';

export interface OutputStatus {
    jobId: string;
    state: 'rendering' | 'review' | 'writing' | 'complete' | 'cancelled' | 'error';
    progress: {completed: number; total: number};
    conflicts: {path: string; existingKind: 'file' | 'folder'; incomingKind: 'file' | 'folder'; canOverwrite: boolean}[];
    files?: string[];
    destination: string;
    error?: PreviewError & {code?: string};
}

export type ServiceResponse<T = unknown> =
    | {ok: true; data: T}
    | {ok: false; error: PreviewError & {code?: string}};

export interface GenerationResult {
    destination: string;
    files: string[];
}
