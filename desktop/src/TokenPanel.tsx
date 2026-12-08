import {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import type {CSSProperties, FormEvent, KeyboardEvent} from 'react';
import {Editor, discardEditorModel, focusEditor} from './Editor';
import type {EditorProps} from './Editor';
import {Icon} from './icons';
import {Modal} from './Modal';
import {Splitter} from './Splitter';
import type {CustomToken, PythonSettings} from './serviceTypes';
import './tokens.css';

interface TokenPanelProps {
    settings: PythonSettings;
    onChange: (settings: PythonSettings) => void;
    theme: 'light' | 'dark';
    fontSize: number;
    disabled?: boolean;
    hidden?: boolean;
    selected: string;
    onSelect: (name: string) => void;
    search: string;
    onSearch: (value: string) => void;
    listWidth: number;
    onListWidthChange: (width: number) => void;
    catalog?: EditorProps['catalog'];
}

type Action = 'new' | 'rename' | 'duplicate' | 'delete';
const tokenPath = (name: string) => `tokens/${encodeURIComponent(name)}.py`;
const definition = (value: string | CustomToken): CustomToken => typeof value === 'string' ? {type: 'text', value} : value;
const nameError = (name: string) => /^[A-Za-z_][A-Za-z0-9_]*$/.test(name) ? '' : 'Use letters, numbers and underscores, starting with a letter or underscore.';

function copyName(name: string, tokens: PythonSettings['custom_tokens']) {
    const base = name.replace(/[^A-Za-z0-9_]/g, '_').replace(/^(?=[0-9])/, '_') || 'token';
    let next = `${base}_copy`;
    let number = 2;
    while (Object.hasOwn(tokens, next)) next = `${base}_copy_${number++}`;
    return next;
}

export function TokenPanel({settings, onChange, theme, fontSize, disabled = false, selected, onSelect,
    search, onSearch, listWidth, onListWidthChange, catalog, hidden = false}: TokenPanelProps) {
    const [operation, setOperation] = useState<{kind: Action; name: string} | null>(null);
    const [draftName, setDraftName] = useState('');
    const [operationError, setOperationError] = useState('');
    const [menu, setMenu] = useState<{name: string; x: number; y: number} | null>(null);
    const [notice, setNotice] = useState('');
    const list = useRef<HTMLDivElement>(null);
    const editorHost = useRef<HTMLDivElement>(null);
    const actions = useRef<HTMLDivElement>(null);
    const pendingRowFocus = useRef<string | null>(null);
    const latest = useRef(settings);
    latest.current = settings;
    const inventory = JSON.stringify(Object.keys(settings.custom_tokens));
    const names = useMemo(() => (JSON.parse(inventory) as string[]).sort((a, b) => a.localeCompare(b)), [inventory]);
    const visible = useMemo(() => names.filter(name => name.toLowerCase().includes(search.trim().toLowerCase())), [names, search]);
    const active = Object.hasOwn(settings.custom_tokens, selected) ? selected : names[0] || '';
    const token = active ? definition(settings.custom_tokens[active]) : null;
    const reference = `{mp:${active}}`;
    const row = (name: string) => [...list.current?.querySelectorAll<HTMLElement>('[role="option"]') || []].find(element => element.dataset.tokenName === name);
    const focusRow = (name: string) => {
        const element = row(name);
        if (element) {
            element.focus(); element.scrollIntoView({block: 'nearest'});
        } else list.current?.closest('.token-library')?.querySelector<HTMLElement>('[aria-label="Token actions"], input')?.focus();
    };
    const activate = (name: string, focus = false) => {
        onSelect(name);
        if (focus) {
            // Native dialogs keep background controls inert until removed.
            // Restore focus in that commit, before later user input can arrive.
            if (operation) pendingRowFocus.current = name;
            else focusRow(name);
        }
    };

    useLayoutEffect(() => {
        if (operation || pendingRowFocus.current === null) return;
        const name = pendingRowFocus.current;
        pendingRowFocus.current = null;
        focusRow(name);
    }, [operation, active, inventory, search]);
    useEffect(() => {if (hidden) setMenu(null);}, [hidden]);
    useEffect(() => {if (active !== selected) onSelect(active);}, [active, selected, onSelect]);
    useEffect(() => {row(active)?.scrollIntoView({block: 'nearest'});}, [active, search, inventory]);
    useEffect(() => {
        if (!notice) return;
        const timer = setTimeout(() => setNotice(''), 2400);
        return () => clearTimeout(timer);
    }, [notice]);
    useEffect(() => {
        if (!menu) return;
        const element = actions.current!;
        const rect = element.getBoundingClientRect();
        element.style.left = `${Math.max(8, Math.min(menu.x, window.innerWidth - rect.width - 8))}px`;
        element.style.top = `${Math.max(8, Math.min(menu.y, window.innerHeight - rect.height - 8))}px`;
        element.querySelector<HTMLButtonElement>('button')?.focus();
        const pointer = (event: PointerEvent) => {if (!element.contains(event.target as Node)) setMenu(null);};
        const key = (event: globalThis.KeyboardEvent) => {
            if (event.key === 'Escape' || event.key === 'Tab') {
                event.preventDefault(); setMenu(null); focusRow(menu.name);
            }
        };
        const close = () => setMenu(null);
        document.addEventListener('pointerdown', pointer);
        document.addEventListener('keydown', key);
        window.addEventListener('resize', close);
        return () => {
            document.removeEventListener('pointerdown', pointer);
            document.removeEventListener('keydown', key);
            window.removeEventListener('resize', close);
        };
    }, [menu]);

    const commit = (custom_tokens: PythonSettings['custom_tokens']) => {
        if (disabled) return;
        latest.current = {...latest.current, custom_tokens};
        onChange(latest.current);
    };
    const update = (name: string, value: string, type: CustomToken['type']) => {
        const tokens = latest.current.custom_tokens;
        if (!Object.hasOwn(tokens, name) || disabled) return;
        if (definition(tokens[name]).type !== type) discardEditorModel(tokenPath(name));
        commit({...tokens, [name]: {type, value}});
    };
    const begin = (kind: Action, name = active) => {
        if (disabled) return;
        setMenu(null);
        setOperation({kind, name});
        setDraftName(kind === 'new' ? '' : kind === 'duplicate' ? copyName(name, latest.current.custom_tokens) : name);
        setOperationError('');
    };
    const closeDialog = () => {pendingRowFocus.current = active; setOperation(null);};
    const finish = (event: FormEvent) => {
        event.preventDefault();
        if (!operation || disabled) return;
        const tokens = latest.current.custom_tokens;
        if (operation.kind !== 'new' && !Object.hasOwn(tokens, operation.name)) {setOperationError('That token is no longer available.'); return;}
        if (operation.kind === 'delete') {
            const next = {...tokens};
            delete next[operation.name];
            discardEditorModel(tokenPath(operation.name));
            commit(next);
            const remaining = visible.filter(name => name !== operation.name);
            const selectedName = remaining[Math.min(visible.indexOf(operation.name), remaining.length - 1)] || names.find(name => name !== operation.name) || '';
            activate(selectedName, true);
            setOperation(null);
            return;
        }
        const name = draftName.trim();
        const invalid = nameError(name);
        if (invalid) {setOperationError(invalid); return;}
        if (name === operation.name && operation.kind === 'rename') {closeDialog(); return;}
        if (Object.hasOwn(tokens, name)) {setOperationError('That token already exists. Choose another name.'); return;}
        const value: CustomToken = operation.kind === 'new' ? {type: 'text', value: ''} : {...definition(tokens[operation.name])};
        // A reused name must not inherit a deleted token's undo stack.
        discardEditorModel(tokenPath(name));
        if (operation.kind === 'rename') {
            discardEditorModel(tokenPath(operation.name));
            commit(Object.fromEntries(Object.entries(tokens).map(([key, token]) => key === operation.name ? [name, value] : [key, token])));
        } else commit({...tokens, [name]: value});
        onSearch('');
        activate(name, true);
        setOperation(null);
    };
    const openMenu = (name: string, x: number, y: number) => {
        if (disabled) return;
        activate(name);
        setMenu({name, x, y});
    };
    const keys = (event: KeyboardEvent<HTMLDivElement>, name: string) => {
        const index = visible.indexOf(name);
        const next = event.key === 'ArrowDown' ? Math.min(index + 1, visible.length - 1)
            : event.key === 'ArrowUp' ? Math.max(0, index - 1) : event.key === 'Home' ? 0 : event.key === 'End' ? visible.length - 1 : -1;
        if (next >= 0) {event.preventDefault(); activate(visible[next], true);}
        else if (event.key === 'Enter') {event.preventDefault(); focusEditor(tokenPath(name));}
        else if (event.key === 'F2') {event.preventDefault(); begin('rename', name);}
        else if (event.key === 'ContextMenu' || event.shiftKey && event.key === 'F10') {
            event.preventDefault(); const rect = event.currentTarget.getBoundingClientRect(); openMenu(name, rect.left + 12, rect.bottom);
        }
    };

    return <div className="library-grid token-library" style={{'--token-list-width': `${listWidth}px`} as CSSProperties}>
        <aside className="file-sidebar token-sidebar">
            <label className="search"><Icon name="search" size={14} /><input aria-label="Search tokens" placeholder="Search tokens" value={search}
                onChange={event => onSearch(event.target.value)} onKeyDown={event => {
                    if (event.key === 'ArrowDown' && visible[0]) {event.preventDefault(); activate(visible[0], true);}
                }} />{search && <button aria-label="Clear search" onClick={() => onSearch('')}><Icon name="close" size={12} /></button>}</label>
            <div className="token-index" ref={list} role="listbox" aria-label="Custom tokens">
                {visible.map(name => <div key={name} data-token-name={name} className={`token-index-row ${active === name ? 'selected' : ''}`} role="option" aria-label={name}
                    aria-selected={active === name} tabIndex={active === name || !visible.includes(active) && name === visible[0] ? 0 : -1}
                    onClick={() => activate(name)} onDoubleClick={() => begin('rename', name)} onKeyDown={event => keys(event, name)}
                    onContextMenu={event => {event.preventDefault(); openMenu(name, event.clientX, event.clientY);}}>
                    <span className="token-name" title={name}>{name}</span><span className="token-kind">{definition(settings.custom_tokens[name]).type === 'python' ? 'Python' : 'Text'}</span>
                </div>)}
                {!visible.length && <div className="index-empty">{names.length ? <>No matching tokens.<button className="text-button" onClick={() => onSearch('')}>Clear filters</button></> : 'No custom tokens yet.'}</div>}
            </div>
            <div className="library-actions"><button className="icon-button" aria-label="New token" title="New token" disabled={disabled} onClick={() => begin('new')}><Icon name="plus" /></button>
                <span className="index-count">{visible.length}{visible.length !== names.length ? ` of ${names.length}` : ''} {names.length === 1 ? 'token' : 'tokens'}</span></div>
        </aside>
        <Splitter label="Token list" value={listWidth} onChange={onListWidthChange} min={160} max={720} fitPanel />
        <section className="file-editor editor-pane token-detail">
            {token ? <>
                <div className="editor-heading token-detail-heading"><strong>{active}</strong><select aria-label={`Type for token ${active}`} value={token.type} disabled={disabled}
                    onChange={event => update(active, definition(latest.current.custom_tokens[active]).value, event.target.value as CustomToken['type'])}><option value="text">Text</option><option value="python">Python</option></select>
                    <button className="icon-button more-button" aria-label="Token actions" title="Rename, duplicate or delete" disabled={disabled} onClick={event => {
                        const rect = event.currentTarget.getBoundingClientRect(); openMenu(active, rect.right - 180, rect.bottom + 4);
                    }}>···</button></div>
                <div className="editor-host token-single-editor" data-testid={`token-editor-${active}`} ref={editorHost}>
                    <Editor path={tokenPath(active)} language={token.type === 'python' ? 'python' : 'plaintext'} value={token.value} onChange={value => update(active, value, token.type)}
                        theme={theme} fontSize={fontSize} readOnly={disabled} catalog={catalog} ariaLabel={`Token ${active}`} />
                </div>
                <div className="token-footer"><span>Reference: <code>{reference}</code></span><button className="text-button" aria-label="Copy reference" title="Copy reference" onClick={async () => {
                    try {await navigator.clipboard.writeText(reference); setNotice('Token reference copied');}
                    catch {setNotice(`Could not copy. Reference: ${reference}`);}
                }}><span className="token-copy-label">Copy reference</span><span className="token-copy-icon"><Icon name="copy" size={16} /></span></button></div>
            </> : <div className="token-editor-empty">Create a token to begin.<button className="text-button" disabled={disabled} onClick={() => begin('new')}>New token</button></div>}
        </section>
        {menu && <div className="token-context-menu" ref={actions} role="menu" aria-label="Token actions" style={{left: menu.x, top: menu.y}} onKeyDown={event => {
            if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
            event.preventDefault(); const buttons = [...actions.current!.querySelectorAll('button')]; const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
            buttons[event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length]?.focus();
        }}>{(['rename', 'duplicate', 'delete'] as const).map(kind => <button role="menuitem" key={kind} onClick={() => begin(kind, menu.name)}>{kind[0].toUpperCase() + kind.slice(1)}…</button>)}</div>}
        {operation && <Modal title={`${operation.kind[0].toUpperCase() + operation.kind.slice(1)} token`} onClose={closeDialog} busy={disabled}>
            <form onSubmit={finish}>
                {operation.kind === 'delete' ? <p>Delete <code>{operation.name}</code> from your custom tokens?</p> : <label className="name-label">Name<input data-autofocus data-select-name="all" aria-label="Token name" value={draftName} disabled={disabled} spellCheck={false} autoComplete="off"
                    onChange={event => {setDraftName(event.target.value); setOperationError('');}} /></label>}
                {operation.kind === 'rename' && <p className="muted">After renaming, update any <code>{`{mp:${operation.name}}`}</code> references in your templates.</p>}
                {operation.kind === 'duplicate' && <p className="muted">The copy includes this token’s current value and type.</p>}
                <p className="muted token-save-note">Save changes to keep this in your library.</p>
                {operationError && <p className="form-error" role="alert">{operationError}</p>}
                <footer className="dialog-footer"><button type="button" className="secondary-button" disabled={disabled} onClick={closeDialog}>Cancel</button>
                    <button type="submit" className="primary-button" disabled={disabled}>{operation.kind === 'new' ? 'Create token' : operation.kind[0].toUpperCase() + operation.kind.slice(1)}</button></footer>
            </form>
        </Modal>}
        {notice && <div className="toast" role="status">{notice}</div>}
    </div>;
}
