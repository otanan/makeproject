import type {PythonSettings} from './serviceTypes';

export interface BinaryAsset {assetId: string; size: number;}
export type BinaryValue = string | BinaryAsset;

export interface TreeNode {
    name: string;
    path: string;
    kind: 'file' | 'folder';
    children?: TreeNode[];
    content?: string;
    dataUrl?: string;
    asset?: BinaryAsset;
    sourceTemplate?: string;
}

export interface PreviewRequest {
    revision: number;
    expectedLocation?: string;
    yaml: string;
    title: string;
    tokens: Record<string, string>;
    files: Record<string, string>;
    projects?: Record<string, string>;
    binaryFiles?: Record<string, BinaryValue>;
    settings?: PythonSettings;
}

export interface PreviewError {
    message: string;
    line?: number;
    template_name?: string;
    template_kind?: string;
    template_line?: number;
}

export interface PreviewResult {
    revision: number;
    tree: TreeNode[];
    elapsed_ms: number;
    error?: PreviewError;
    warning?: PreviewError;
    fields?: TemplateField[];
    description?: string;
}

export interface Workspace {
    projects: Record<string, string>;
    files: Record<string, string>;
    folders: string[];
    projectFolders?: string[];
    binaryFiles?: Record<string, BinaryValue>;
}

export interface TemplateField {
    token: string;
    label: string;
    placeholder?: string;
    default?: string;
}

export interface CompletionCatalog {
    files: string[];
    folders: string[];
    projects: string[];
    tokens: string[];
}
