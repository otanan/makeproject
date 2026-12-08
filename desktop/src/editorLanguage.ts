import * as monaco from 'monaco-editor/editor/editor.api';
import {templateSuggestions} from './editorCompletions';
import {projectYamlTokenizer} from './projectYamlLanguage';
import type {CompletionCatalog} from './types';

const catalogs = new Map<string, CompletionCatalog>();
const emptyCatalog: CompletionCatalog = {files: [], folders: [], projects: [], tokens: []};
let registered = false;

export function setModelCatalog(model: monaco.editor.ITextModel, catalog?: CompletionCatalog) {
    if (catalog) catalogs.set(model.uri.toString(), catalog);
    else catalogs.delete(model.uri.toString());
}

function registerThemes() {
    for (const dark of [true, false]) {
        const background = dark ? '#202124' : '#ffffff';
        const foreground = dark ? '#e1e2e5' : '#292b30';
        const muted = dark ? '#858992' : '#777b83';
        const accent = dark ? '#85bcb1' : '#247b70';
        monaco.editor.defineTheme(dark ? 'makeproject-dark' : 'makeproject-light', {
            base: dark ? 'vs-dark' : 'vs',
            inherit: true,
            rules: [
                {token: 'comment', foreground: dark ? '858992' : '777b83', fontStyle: 'italic'},
                {token: 'keyword', foreground: dark ? 'c5a5d6' : '8754a0'},
                {token: 'string', foreground: dark ? 'd4bd8b' : '8e6529'},
                {token: 'number', foreground: dark ? 'dcb599' : 'ad6840'},
                {token: 'type', foreground: dark ? 'c5a5d6' : '8754a0'},
                {token: 'template', foreground: dark ? '85bcb1' : '247b70'},
                {token: 'delimiter', foreground: dark ? 'b0b4bd' : '626771'},
            ],
            colors: {
                'editor.background': background,
                'editor.foreground': foreground,
                'editorLineNumber.foreground': muted,
                'editorLineNumber.activeForeground': foreground,
                'editorCursor.foreground': accent,
                'editor.selectionBackground': dark ? '#42605a' : '#c6e2d9',
                'editor.inactiveSelectionBackground': dark ? '#324540' : '#dcece7',
                'editor.lineHighlightBackground': dark ? '#ffffff04' : '#00000003',
                'editor.lineHighlightBorder': '#00000000',
                'editorIndentGuide.background1': dark ? '#3a3c4255' : '#dcdedd88',
                'editorIndentGuide.activeBackground1': dark ? '#686c75' : '#b2b7ba',
                'editorWidget.background': dark ? '#2c2d31' : '#f4f4f3',
                'editorWidget.border': dark ? '#4a4d54' : '#cdd0cf',
                'editorSuggestWidget.background': dark ? '#2c2d31' : '#f4f4f3',
                'editorSuggestWidget.foreground': foreground,
                'editorSuggestWidget.border': dark ? '#4a4d54' : '#cdd0cf',
                'editorSuggestWidget.selectedBackground': dark ? '#42605a' : '#dcece7',
                'editorSuggestWidget.selectedForeground': foreground,
                'editorSuggestWidget.highlightForeground': accent,
                'editorSuggestWidget.focusHighlightForeground': accent,
                'list.hoverBackground': dark ? '#34363c' : '#e9ebea',
                'input.background': dark ? '#34363c' : '#e9ebea',
                'input.foreground': foreground,
                'input.border': '#00000000',
                'focusBorder': accent,
                'scrollbarSlider.background': dark ? '#777b853a' : '#777b8528',
                'scrollbarSlider.hoverBackground': dark ? '#777b8560' : '#777b8548',
                'scrollbarSlider.activeBackground': dark ? '#777b8580' : '#777b8560',
                'editorOverviewRuler.border': '#00000000',
            },
        });
    }
}

export function registerEditorLanguages() {
    if (registered) return;
    registered = true;
    registerThemes();

    const pythonRules: monaco.languages.IMonarchLanguageRule[] = [
        [/[a-zA-Z_]\w*/, {cases: {'@pythonKeywords': 'keyword', '@default': 'identifier'}}],
        [/\d+(?:\.\d+)?/, 'number'],
        [/'(?:[^'\\]|\\.)*'/, 'string'],
        [/"(?:[^"\\]|\\.)*"/, 'string'],
        [/[()[\],.:+*/%=<>!-]/, 'delimiter'],
    ];
    const tokenRules: monaco.languages.IMonarchLanguageRule[] = [
        [/\{\s*mp\.py\s*:/, {token: 'template', next: '@inlinePython'}],
        [/\{\s*mp:[^}\n]*\}/, 'template'],
    ];
    const pythonKeywords = ['True', 'False', 'None', 'and', 'or', 'not', 'if', 'else', 'for', 'in', 'return', 'import', 'from', 'as', 'def', 'class', 'lambda', 'with', 'try', 'except', 'raise', 'while', 'pass', 'yield', 'break', 'continue', 'is'];
    const sharedStates = {
        inlinePython: [
            [/\}/, {token: 'template', next: '@pop'}],
            ...pythonRules,
        ] as monaco.languages.IMonarchLanguageRule[],
        quotedDouble: [
            ...tokenRules,
            [/\\./, 'string.escape'],
            [/"/, {token: 'string', next: '@pop'}],
            [/[^"\\{]+/, 'string'],
            [/./, 'string'],
        ] as monaco.languages.IMonarchLanguageRule[],
        quotedSingle: [
            ...tokenRules,
            [/''/, 'string.escape'],
            [/'/, {token: 'string', next: '@pop'}],
            [/[^'{]+/, 'string'],
            [/./, 'string'],
        ] as monaco.languages.IMonarchLanguageRule[],
    };

    for (const id of ['yaml', 'typst', 'python', 'markdown', 'latex', 'plaintext']) {
        if (id !== 'plaintext') monaco.languages.register({id});
        if (id !== 'plaintext') monaco.languages.setLanguageConfiguration(id, {
            comments: id === 'typst' ? {lineComment: '//', blockComment: ['/*', '*/']} : id === 'latex' ? {lineComment: '%'} : {lineComment: '#'},
            brackets: [['{', '}'], ['[', ']'], ['(', ')']],
            autoClosingPairs: [
                {open: '{', close: '}'}, {open: '[', close: ']'}, {open: '(', close: ')'},
                {open: '"', close: '"', notIn: ['string']}, {open: "'", close: "'", notIn: ['string', 'comment']},
            ],
            surroundingPairs: [{open: '{', close: '}'}, {open: '[', close: ']'}, {open: '(', close: ')'}, {open: '"', close: '"'}, {open: "'", close: "'"}],
            folding: {offSide: id === 'yaml' || id === 'python'},
        });
        const root: monaco.languages.IMonarchLanguageRule[] = [...tokenRules];
        if (id === 'yaml') root.push(
            [/#.*$/, 'comment'],
            [/([\w-]+)(\s*:)/, ['keyword', 'delimiter']],
            [/"/, {token: 'string', next: '@quotedDouble'}],
            [/'/, {token: 'string', next: '@quotedSingle'}],
            [/\b(?:true|false|null|yes|no)\b/, 'keyword'],
            [/\b\d+(?:\.\d+)?\b/, 'number'],
            [/[-:[\]{},|>]/, 'delimiter'],
        );
        else if (id === 'typst') root.push(
            [/\/\/.*$/, 'comment'],
            [/\/\*/, {token: 'comment', next: '@blockComment'}],
            [/#(?:let|import|include|show|set|if|else|for|while|return|break|continue|context)\b/, 'keyword'],
            [/"/, {token: 'string', next: '@quotedDouble'}],
            [/\b(?:true|false|none|auto)\b/, 'keyword'],
            [/\b\d+(?:\.\d+)?(?:pt|em|cm|mm|%)?\b/, 'number'],
            [/^\s*=+.*$/, 'type'],
            [/[()[\]{},:]/, 'delimiter'],
        );
        else if (id === 'python') root.push([/#.*$/, 'comment'], ...pythonRules);
        else if (id === 'latex') root.push([/%.*$/, 'comment'], [/\\[a-zA-Z]+/, 'keyword'], [/[{}]/, 'delimiter']);
        else if (id === 'markdown') root.push([/^#+.*$/, 'type'], [/`[^`]+`/, 'string'], [/\*\*[^*]+\*\*/, 'keyword']);
        monaco.languages.setMonarchTokensProvider(id, {
            pythonKeywords,
            tokenizer: {
                ...(id === 'yaml' ? projectYamlTokenizer(root) : {root}),
                ...sharedStates,
                blockComment: [[/\*\//, {token: 'comment', next: '@pop'}], [/./, 'comment']],
            },
        });

        monaco.languages.registerCompletionItemProvider(id, {
            triggerCharacters: [':', '/', '{', '.', ' '],
            provideCompletionItems(model, position) {
                const items = templateSuggestions(model.getLineContent(position.lineNumber), position.column, catalogs.get(model.uri.toString()) ?? emptyCatalog, id);
                return {
                    // Monaco keeps its existing suggest widget while filtering these results.
                    // No popup recreation or React state participates in typing.
                    incomplete: false,
                    suggestions: items.map(item => ({
                        label: item.label,
                        insertText: item.insertText,
                        detail: item.detail,
                        kind: item.kind === 'folder' ? monaco.languages.CompletionItemKind.Folder
                            : item.kind === 'file' ? monaco.languages.CompletionItemKind.File
                                : item.kind === 'token' ? monaco.languages.CompletionItemKind.Variable
                                    : monaco.languages.CompletionItemKind.Keyword,
                        filterText: item.kind === 'file' || item.kind === 'folder' ? item.insertText : item.label,
                        range: new monaco.Range(position.lineNumber, item.startColumn, position.lineNumber, item.endColumn),
                        insertTextRules: item.snippet ? monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet : undefined,
                        sortText: `${item.kind === 'file' ? '0' : item.kind === 'folder' ? '1' : '2'}-${item.label}`,
                    })),
                };
            },
        });
    }
}

export function languageForPath(path: string, requested?: string): string {
    if (requested && ['yaml', 'typst', 'python', 'markdown', 'latex', 'plaintext'].includes(requested)) return requested;
    const extension = path.split('.').pop()?.toLowerCase();
    return ({yaml: 'yaml', yml: 'yaml', typ: 'typst', py: 'python', md: 'markdown', tex: 'latex', sty: 'latex', cls: 'latex'} as Record<string, string>)[extension ?? ''] ?? 'plaintext';
}
