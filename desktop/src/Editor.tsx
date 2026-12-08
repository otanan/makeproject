import {recordStartupEditor} from './startupProfile';
import {useEffect, useRef} from 'react';
import * as monaco from 'monaco-editor/editor/editor.api';
import 'monaco-editor/editor/browser/coreCommands';
import 'monaco-editor/editor/contrib/bracketMatching/browser/bracketMatching';
import 'monaco-editor/editor/contrib/clipboard/browser/clipboard';
import 'monaco-editor/editor/contrib/comment/browser/comment';
import 'monaco-editor/editor/contrib/contextmenu/browser/contextmenu';
import 'monaco-editor/editor/contrib/cursorUndo/browser/cursorUndo';
import 'monaco-editor/editor/contrib/find/browser/findController';
import 'monaco-editor/features/find/register';
import 'monaco-editor/editor/contrib/folding/browser/folding';
import 'monaco-editor/editor/contrib/fontZoom/browser/fontZoom';
import 'monaco-editor/editor/contrib/indentation/browser/indentation';
import 'monaco-editor/editor/contrib/lineSelection/browser/lineSelection';
import 'monaco-editor/editor/contrib/linesOperations/browser/linesOperations';
import 'monaco-editor/editor/contrib/multicursor/browser/multicursor';
import 'monaco-editor/editor/contrib/smartSelect/browser/smartSelect';
import 'monaco-editor/editor/contrib/snippet/browser/snippetController2';
import 'monaco-editor/editor/contrib/suggest/browser/suggestController';
import 'monaco-editor/editor/contrib/tokenization/browser/tokenization';
import 'monaco-editor/editor/contrib/wordOperations/browser/wordOperations';
import 'monaco-editor/editor/contrib/wordPartOperations/browser/wordPartOperations';
import 'monaco-editor/editor/standalone/browser/quickAccess/standaloneCommandsQuickAccess';
import 'monaco-editor/editor/standalone/browser/quickAccess/standaloneGotoLineQuickAccess';
import 'monaco-editor/editor/standalone/browser/quickAccess/standaloneGotoSymbolQuickAccess';
import EditorWorker from './editor.worker?worker';
import {languageForPath, registerEditorLanguages, setModelCatalog} from './editorLanguage';
import type {CompletionCatalog} from './types';
import type {ManagementResult} from './serviceTypes';
import {mapTextOffset, textChanges} from './editorRefactor';

globalThis.MonacoEnvironment = {
    getWorker: () => new EditorWorker(),
};
registerEditorLanguages();

export interface EditorProps {
    value: string;
    onChange?: (value: string) => void;
    language?: string;
    path?: string;
    /** A document's identity is independent of temporary editing locks. */
    modelRole?: 'source' | 'preview';
    readOnly?: boolean;
    catalog?: CompletionCatalog;
    theme?: 'light' | 'dark';
    fontSize?: number;
    compact?: boolean;
    revealLine?: number;
    onCursorChange?: (position: {lineNumber: number; column: number}) => void;
    ariaLabel?: string;
}

interface CachedModel {
    model: monaco.editor.ITextModel;
    viewState: monaco.editor.ICodeEditorViewState | null;
    active: number;
    lastUsed: number;
    evicted?: boolean;
}

const modelCache = new Map<string, CachedModel>();
const editors = new Map<string, monaco.editor.IStandaloneCodeEditor>();
const mountedEditors = new Set<monaco.editor.IStandaloneCodeEditor>();
let lastFocusedEditor: monaco.editor.IStandaloneCodeEditor | null = null;
let anonymousSequence = 0;
let modelSequence = 0;
let refactorDepth = 0;
let libraryGeneration = 0;

// Internal editor handles support native menu commands and repeatable browser/native checks.
Object.assign(window, {__makeprojectEditors: editors});

/** A native menu temporarily takes focus without changing the editing target. */
export function editorForMenu(): monaco.editor.IStandaloneCodeEditor | null {
    const active = document.activeElement;
    if (active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement || active instanceof HTMLElement && active.isContentEditable) {
        // Include Monaco's Find/Replace fields here: they are regular text
        // inputs, not the hidden textarea that controls the editor model.
        if (!active.matches('.monaco-editor textarea.inputarea')) return null;
    }
    const visible = (editor: monaco.editor.IStandaloneCodeEditor) => {
        const node = editor.getDomNode();
        return !!node?.isConnected && !node.closest('[hidden], [inert]') && node.getClientRects().length > 0;
    };
    const focused = [...editors.values()].find(editor => editor.hasTextFocus() && visible(editor));
    if (focused) return focused;
    return lastFocusedEditor && visible(lastFocusedEditor) ? lastFocusedEditor : null;
}

function modelKey(path: string, readOnly: boolean) {
    return `${readOnly ? 'preview' : 'source'}/${path}`;
}

function acquireModel(key: string, value: string, language: string) {
    let cached = modelCache.get(key);
    if (!cached || cached.model.isDisposed()) {
        cached = {
            model: monaco.editor.createModel(value, language, monaco.Uri.from({scheme: 'makeproject', path: `/${key}`, query: `model=${++modelSequence}`})),
            viewState: null,
            active: 0,
            lastUsed: performance.now(),
        };
        modelCache.set(key, cached);
    }
    if (cached.model.getLanguageId() !== language) monaco.editor.setModelLanguage(cached.model, language);
    cached.active++;
    cached.lastUsed = performance.now();
    return cached;
}

function releaseModel(cached: CachedModel) {
    cached.active = Math.max(0, cached.active - 1);
    cached.lastUsed = performance.now();
    if (cached.evicted && cached.active === 0 && !cached.model.isDisposed()) {
        setModelCatalog(cached.model);
        cached.model.dispose();
    }
    for (const [prefix, limit] of [['source/', 20], ['preview/', 2]] as const) {
        const idle = [...modelCache.entries()].filter(([key, entry]) => key.startsWith(prefix) && entry.active === 0).sort((a, b) => a[1].lastUsed - b[1].lastUsed);
        for (const [key, entry] of idle.slice(0, Math.max(0, idle.length - limit))) {
            setModelCatalog(entry.model);
            entry.model.dispose();
            modelCache.delete(key);
        }
    }
}

function evictModel(key: string, cached: CachedModel) {
    modelCache.delete(key);
    editors.delete(key);
    cached.evicted = true;
    if (cached.active === 0 && !cached.model.isDisposed()) {
        setModelCatalog(cached.model);
        cached.model.dispose();
    }
}

/** Move keyboard focus into an already mounted source editor. */
export function focusEditor(path: string, line?: number) {
    const editor = editors.get(modelKey(path, false));
    if (!editor) return;
    if (line !== undefined) {
        editor.setPosition({lineNumber: line, column: 1});
        editor.revealLineInCenter(line);
    }
    editor.focus();
}

/** Forget a removed or repurposed token without invalidating other editors. */
export function discardEditorModel(path: string) {
    const key = modelKey(path, false);
    const cached = modelCache.get(key);
    if (!cached) return;
    evictModel(key, cached);
    for (const editor of mountedEditors) {
        if (editor.getModel() !== cached.model) continue;
        if (lastFocusedEditor === editor) lastFocusedEditor = null;
        editor.setModel(null);
    }
}

/** Keep other files' undo stacks intact when a library-level token action is undone. */
export function syncTokenEditors(before: Record<string, string | {type: string; value: string}>, after: Record<string, string | {type: string; value: string}>) {
    refactorDepth++;
    try {
        for (const name of new Set([...Object.keys(before), ...Object.keys(after)])) {
            if (JSON.stringify(before[name]) === JSON.stringify(after[name])) continue;
            const asToken = (value: typeof before[string]) => typeof value === 'string' ? {type: 'text', value} : value;
            const old = asToken(before[name]), next = asToken(after[name]);
            const path = `tokens/${encodeURIComponent(name)}.py`;
            const key = modelKey(path, false);
            const cached = modelCache.get(key);
            if (cached && old && next && old.type === next.type) {
                updateModel(cached, next.value, editors.get(key));
            } else discardEditorModel(path);
        }
    } finally {refactorDepth--;}
}

/** Called before adopting a different library, even if its relative paths match. */
export function resetLibraryEditors() {
    libraryGeneration++;
    lastFocusedEditor = null;
    // Mark every old model first: detaching can emit cursor/content events, and
    // those callbacks must not update the newly selected library's state.
    for (const [key, cached] of modelCache) evictModel(key, cached);
    for (const editor of mountedEditors) editor.setModel(null);
    editors.clear();
}

function updateModel(cached: CachedModel, value: string, editor?: monaco.editor.IStandaloneCodeEditor) {
    const model = cached.model;
    const changes = textChanges(model.getValue(), value);
    if (!changes.length) return;
    const savedView = editor?.saveViewState() || cached.viewState;
    const cursors = savedView?.cursorState.map(cursor => ({
        start: model.getOffsetAt(cursor.selectionStart),
        end: model.getOffsetAt(cursor.position),
    }));
    const firstPosition = savedView ? model.getOffsetAt(savedView.viewState.firstPosition) : null;
    const selections = editor?.getSelections() || savedView?.cursorState.map(cursor => monaco.Selection.fromPositions(cursor.selectionStart, cursor.position)) || null;
    const offsets = selections?.map(selection => ({
        start: model.getOffsetAt(selection.getSelectionStart()),
        end: model.getOffsetAt(selection.getPosition()),
    }));
    const operations = changes.map(change => ({
        range: monaco.Range.fromPositions(model.getPositionAt(change.start), model.getPositionAt(change.end)),
        text: change.text,
        forceMoveMarkers: true,
    }));
    const resultingSelections = () => offsets?.map(selection => monaco.Selection.fromPositions(
        model.getPositionAt(mapTextOffset(selection.start, changes)),
        model.getPositionAt(mapTextOffset(selection.end, changes)),
    )) || null;
    model.pushStackElement();
    model.pushEditOperations(selections, operations, resultingSelections);
    model.pushStackElement();
    if (savedView) {
        savedView.cursorState = savedView.cursorState.map((cursor, index) => ({
            ...cursor,
            selectionStart: model.getPositionAt(mapTextOffset(cursors![index].start, changes)),
            position: model.getPositionAt(mapTextOffset(cursors![index].end, changes)),
        }));
        savedView.viewState.firstPosition = model.getPositionAt(mapTextOffset(firstPosition!, changes));
        cached.viewState = savedView;
        editor?.restoreViewState(savedView);
    } else {
        const nextSelections = resultingSelections();
        if (nextSelections) editor?.setSelections(nextSelections);
    }
}

/** Called before React adopts the new workspace, retaining source model history. */
export function applyLibraryRefactor(result: ManagementResult) {
    refactorDepth++;
    try {
        const workspace = result.session.state.workspace;
        // Remap all keys as one pass, including idle files inside a moved folder.
        const moved: Array<{key: string; nextKey: string; cached: CachedModel; editor?: monaco.editor.IStandaloneCodeEditor}> = [];
        for (const [key, cached] of modelCache) {
            if (!key.startsWith('source/')) continue;
            const deleted = result.deletedPaths.some(item => {
                const prefix = `source/${item.collection}/${item.path}`;
                return key === prefix || key.startsWith(`${prefix}/`);
            });
            if (deleted) {evictModel(key, cached); continue;}
            const move = result.pathMoves.find(item => {
                const prefix = `source/${item.collection}/${item.from}`;
                return key === prefix || key.startsWith(`${prefix}/`);
            });
            if (move) {
                const prefix = `source/${move.collection}/${move.from}`;
                moved.push({key, nextKey: `source/${move.collection}/${move.to}${key.slice(prefix.length)}`, cached, editor: editors.get(key)});
            }
        }
        for (const item of moved) {modelCache.delete(item.key); editors.delete(item.key);}
        for (const item of moved) {
            const displaced = modelCache.get(item.nextKey);
            if (displaced && displaced !== item.cached) evictModel(item.nextKey, displaced);
            modelCache.set(item.nextKey, item.cached);
            if (item.editor) editors.set(item.nextKey, item.editor);
        }
        for (const [key, cached] of modelCache) {
            if (cached.model.isDisposed()) continue;
            const project = key.startsWith('source/projects/');
            const file = key.startsWith('source/files/');
            if (!project && !file) continue;
            const prefix = project ? 'source/projects/' : 'source/files/';
            const text = (project ? workspace.projects : workspace.files)[key.slice(prefix.length)];
            if (text !== undefined) updateModel(cached, text, editors.get(key));
        }
    } finally {
        refactorDepth--;
    }
}

export function Editor(props: EditorProps) {
    const containerRef = useRef<HTMLDivElement>(null);
    const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
    const cachedModelRef = useRef<CachedModel | null>(null);
    const propsRef = useRef(props);
    propsRef.current = props;
    const syncingRef = useRef(false);
    const anonymousPath = useRef(`untitled-${++anonymousSequence}`);
    const path = props.path ?? anonymousPath.current;
    const modelRole = props.modelRole ?? 'source';
    const language = languageForPath(path, props.language);
    const generation = libraryGeneration;

    useEffect(() => {
        const container = containerRef.current!;
        const creating = performance.now();
        const editor = monaco.editor.create(container, {
            model: null,
            theme: propsRef.current.theme === 'light' ? 'makeproject-light' : 'makeproject-dark',
            fontFamily: '"SFMono-Regular", Menlo, Monaco, Consolas, monospace',
            fontSize: propsRef.current.fontSize ?? 13,
            lineHeight: Math.round((propsRef.current.fontSize ?? 13) * 1.65),
            fontLigatures: false,
            minimap: {enabled: false},
            scrollBeyondLastLine: false,
            smoothScrolling: false,
            cursorSmoothCaretAnimation: 'off',
            cursorBlinking: 'blink',
            padding: {top: 8, bottom: propsRef.current.compact ? 8 : 16},
            lineNumbersMinChars: 3,
            lineDecorationsWidth: 8,
            glyphMargin: false,
            folding: true,
            showFoldingControls: 'mouseover',
            guides: {indentation: true, highlightActiveIndentation: true, bracketPairs: false},
            renderLineHighlight: 'line',
            renderWhitespace: 'selection',
            renderControlCharacters: false,
            overviewRulerLanes: 0,
            hideCursorInOverviewRuler: true,
            overviewRulerBorder: false,
            scrollbar: {
                verticalScrollbarSize: 8,
                horizontalScrollbarSize: 8,
                useShadows: false,
                alwaysConsumeMouseWheel: !propsRef.current.compact,
            },
            bracketPairColorization: {enabled: false},
            wordWrap: 'off',
            tabSize: 4,
            insertSpaces: true,
            detectIndentation: false,
            readOnly: propsRef.current.readOnly ?? false,
            domReadOnly: propsRef.current.readOnly ?? false,
            contextmenu: true,
            fixedOverflowWidgets: true,
            suggest: {showWords: false, preview: true, showStatusBar: false, snippetsPreventQuickSuggestions: false},
            suggestFontSize: propsRef.current.fontSize ?? 13,
            suggestLineHeight: 25,
            quickSuggestions: {other: true, comments: false, strings: true},
            quickSuggestionsDelay: 80,
            suggestOnTriggerCharacters: true,
            acceptSuggestionOnEnter: 'smart',
            tabCompletion: 'on',
            parameterHints: {enabled: false},
            stickyScroll: {enabled: false},
            accessibilitySupport: 'auto',
            ariaLabel: propsRef.current.ariaLabel ?? 'Code editor',
            automaticLayout: false,
        });
        recordStartupEditor(performance.now() - creating);
        editorRef.current = editor;
        mountedEditors.add(editor);
        const hasCurrentModel = () => {
            const cached = cachedModelRef.current;
            return Boolean(cached && !cached.evicted && editor.getModel() === cached.model);
        };
        const contentListener = editor.onDidChangeModelContent(() => {
            if (hasCurrentModel() && !syncingRef.current && !refactorDepth && !propsRef.current.readOnly) propsRef.current.onChange?.(editor.getValue());
        });
        const cursorListener = editor.onDidChangeCursorPosition(event => {
            if (hasCurrentModel()) propsRef.current.onCursorChange?.(event.position);
        });
        const focusListener = editor.onDidFocusEditorText(() => {if (hasCurrentModel()) lastFocusedEditor = editor;});
        let frame = 0;
        let lastWidth = -1;
        let lastHeight = -1;
        const layout = () => {
            const width = container.clientWidth;
            const height = container.clientHeight;
            if (width !== lastWidth || height !== lastHeight) {
                lastWidth = width;
                lastHeight = height;
                editor.layout({width, height});
            }
        };
        const observer = new ResizeObserver(() => {
            cancelAnimationFrame(frame);
            frame = requestAnimationFrame(layout);
        });
        observer.observe(container);
        layout();
        return () => {
            observer.disconnect();
            cancelAnimationFrame(frame);
            contentListener.dispose();
            cursorListener.dispose();
            focusListener.dispose();
            mountedEditors.delete(editor);
            if (lastFocusedEditor === editor) lastFocusedEditor = null;
            // React cleans up this editor effect before the model effect below.
            // Save the cursor and scroll position while the editor still owns it.
            const cached = cachedModelRef.current;
            if (cached && editor.getModel() === cached.model) cached.viewState = editor.saveViewState();
            editor.dispose();
            editorRef.current = null;
        };
    }, []);

    useEffect(() => {
        const editor = editorRef.current!;
        const key = modelKey(path, modelRole === 'preview');
        const cached = acquireModel(key, propsRef.current.value, language);
        cachedModelRef.current = cached;
        editor.setModel(cached.model);
        if (cached.viewState) editor.restoreViewState(cached.viewState);
        setModelCatalog(cached.model, propsRef.current.catalog);
        editors.set(key, editor);
        return () => {
            if (editor.getModel() === cached.model) cached.viewState = editor.saveViewState();
            if (editors.get(key) === editor) editors.delete(key);
            if (cachedModelRef.current === cached) cachedModelRef.current = null;
            releaseModel(cached);
        };
    }, [path, language, modelRole, generation]);

    useEffect(() => {
        const editor = editorRef.current!;
        const model = editor.getModel();
        if (!model || model.getValue() === props.value) return;
        syncingRef.current = true;
        try {
            if (modelRole === 'preview') {
                const state = editor.saveViewState();
                model.setValue(props.value);
                if (state) editor.restoreViewState(state);
            } else {
                const selections = editor.getSelections();
                model.pushStackElement();
                model.pushEditOperations(selections, [{range: model.getFullModelRange(), text: props.value}], () => selections);
                model.pushStackElement();
            }
        } finally {
            syncingRef.current = false;
        }
    }, [props.value, path, language, modelRole, generation]);

    useEffect(() => {
        const model = editorRef.current?.getModel();
        if (model) setModelCatalog(model, props.catalog);
    }, [props.catalog, path]);

    useEffect(() => {
        editorRef.current?.updateOptions({
            readOnly: props.readOnly ?? false,
            domReadOnly: props.readOnly ?? false,
        });
    }, [props.readOnly]);

    useEffect(() => {
        const fontSize = props.fontSize ?? 13;
        editorRef.current?.updateOptions({
            fontSize,
            lineHeight: Math.round(fontSize * 1.65),
            suggestFontSize: fontSize,
            padding: {top: 8, bottom: props.compact ? 8 : 16},
            scrollbar: {alwaysConsumeMouseWheel: !props.compact},
            ariaLabel: props.ariaLabel ?? `${modelRole === 'preview' ? 'Generated preview' : 'Source editor'}: ${path}`,
        });
    }, [props.fontSize, props.ariaLabel, props.compact, path, modelRole]);

    useEffect(() => {
        monaco.editor.setTheme(props.theme === 'light' ? 'makeproject-light' : 'makeproject-dark');
    }, [props.theme]);

    useEffect(() => {
        if (!props.revealLine) return;
        const editor = editorRef.current;
        if (!editor) return;
        const line = Math.max(1, Math.min(props.revealLine, editor.getModel()?.getLineCount() ?? 1));
        editor.setPosition({lineNumber: line, column: 1});
        editor.revealLineInCenter(line);
        editor.focus();
    }, [props.revealLine, path]);

    return <div className="code-editor" ref={containerRef} data-editor-path={path} style={{width: '100%', height: '100%', minWidth: 0, minHeight: 0, overflow: 'hidden'}} />;
}

export default Editor;
