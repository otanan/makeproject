import type {CompletionCatalog} from './types';

export interface TemplateSuggestion {
    label: string;
    insertText: string;
    detail: string;
    kind: 'file' | 'folder' | 'keyword' | 'token';
    startColumn: number;
    endColumn: number;
    snippet?: boolean;
}

const keywordDetails: Record<string, string> = {
    file: 'Name of a generated file',
    folder: 'Name of a generated folder',
    contents: 'Items inside a generated folder',
    template: 'Use a file template or a template folder',
    file_template: 'Include a file template using its original name',
    folder_template: 'Include a template folder',
    project_template: 'Include a project template',
    content: 'Inline content for a generated file',
};

function closingQuoteIndex(value: string, quote: string): number {
    for (let index = 1; index < value.length; index++) {
        if (quote === '"' && value[index] === '\\') {
            index++;
        } else if (value[index] === quote) {
            if (quote === "'" && value[index + 1] === "'") index++;
            else return index;
        }
    }
    return -1;
}

export function templateSuggestions(
    line: string,
    column: number,
    catalog: CompletionCatalog,
    language = 'yaml',
): TemplateSuggestion[] {
    const prefix = line.slice(0, column - 1);
    const token = /\{\s*mp(?::[\w.-]*|\.p?y?(?::\s*)?)?$/.exec(prefix);
    if (token) {
        const closing = line.indexOf('}', column - 1);
        const endColumn = closing >= 0 ? closing + 2 : column;
        const startColumn = token.index + 1;
        const tokens = [...new Set(['title', 'filename', 'date', 'year', ...catalog.tokens])];
        return [
            ...tokens.map(name => ({
                label: `{mp:${name}}`,
                insertText: `{mp:${name}}`,
                detail: 'Template token',
                kind: 'token' as const,
                startColumn,
                endColumn,
            })),
            {
                label: '{mp.py: …}',
                insertText: '{mp.py: ${1:2 + 3}}',
                detail: 'Evaluate an inline Python expression',
                kind: 'token',
                startColumn,
                endColumn,
                snippet: true,
            },
        ];
    }

    if (language !== 'yaml') return [];
    if (/^\s*#/.test(prefix)) return [];

    const reference = /^(\s*(?:-\s*)?(template|file[_-]template|folder[_-]template|project[_-]template)\s*:\s*)(["']?)([^\n]*)$/.exec(prefix);
    if (reference) {
        const [, leader, rawKey, quote, typed] = reference;
        if (quote && closingQuoteIndex(quote + typed, quote) >= 0) return [];
        if (!quote && /\s#/.test(typed)) return [];
        const key = rawKey.replace('-', '_');
        const source = key === 'project_template'
            ? catalog.projects.map(path => ({path, kind: 'file' as const, detail: 'Project template'}))
            : key === 'folder_template'
                ? catalog.folders.map(path => ({path, kind: 'folder' as const, detail: 'Template folder'}))
                : [
                    ...catalog.files.map(path => ({path, kind: 'file' as const, detail: 'File template'})),
                    ...(key === 'template' ? catalog.folders.map(path => ({path, kind: 'folder' as const, detail: 'Template folder'})) : []),
                ];
        const startColumn = leader.length + 1;
        const rest = line.slice(leader.length);
        let end = rest.length;
        if (quote) {
            const close = closingQuoteIndex(rest, quote);
            if (close >= 0) end = close + 1;
        } else {
            const comment = rest.search(/\s+#/);
            if (comment >= 0) end = comment;
            while (end > 0 && /\s/.test(rest[end - 1])) end--;
        }
        const endColumn = Math.max(column, leader.length + end + 1);
        return source.map(({path, kind, detail}) => {
            const insertText = quote === "'"
                ? `'${path.replaceAll("'", "''")}'`
                : quote === '"' || /[:#\[\]{},]|^[-?&*!|>'"%@`\s]|\s$/.test(path)
                    || /^(?:null|true|false|yes|no|on|off|~|[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)$/i.test(path)
                    ? JSON.stringify(path)
                    : path;
            return {label: path, insertText, detail, kind, startColumn, endColumn};
        });
    }

    const keyword = /^(\s*(?:-\s*)?)([\w-]*)$/.exec(prefix);
    if (!keyword) return [];
    const startColumn = keyword[1].length + 1;
    const remainder = line.slice(startColumn - 1).match(/^[\w-]*/)?.[0] ?? '';
    const hasColon = /^\s*:/.test(line.slice(startColumn - 1 + remainder.length));
    return Object.entries(keywordDetails).map(([name, detail]) => ({
        label: name,
        insertText: hasColon ? name : `${name}: `,
        detail,
        kind: 'keyword',
        startColumn,
        endColumn: startColumn + remainder.length,
    }));
}
