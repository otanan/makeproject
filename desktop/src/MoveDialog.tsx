import {useMemo, useState} from 'react';
import {Modal} from './Modal';
import type {Collection} from './serviceTypes';
import type {TreeNode} from './types';
import './moveDialog.css';

export function MoveDialog({node, collection, folders, busy, onMove, onClose}: {
    node: TreeNode;
    collection: Collection;
    folders: string[];
    busy: boolean;
    onMove: (folder: string) => Promise<void>;
    onClose: () => void;
}) {
    const parent = node.path.includes('/') ? node.path.slice(0, node.path.lastIndexOf('/')) : '';
    const [target, setTarget] = useState(parent);
    const [query, setQuery] = useState('');
    const [error, setError] = useState('');
    const options = useMemo(() => ['', ...new Set(folders)].filter(folder =>
        (node.kind !== 'folder' || folder !== node.path && !folder.startsWith(`${node.path}/`))
        && (!query || folder.toLowerCase().includes(query.toLowerCase()))).sort((a, b) => a.localeCompare(b)), [folders, node.path, node.kind, query]);
    return <Modal title={`Move ${node.kind === 'folder' ? 'folder' : 'template'}`} onClose={onClose} busy={busy}>
        <p className="dialog-intro">Choose a destination for <strong>{node.path}</strong>. Template references will follow the move.</p>
        <input data-autofocus aria-label="Find destination folder" placeholder="Find a folder" value={query} disabled={busy} onChange={event => setQuery(event.target.value)} />
        <label className="name-label move-folder-label">Destination folder
            <select className="move-folder-list" aria-label="Destination folder" size={9} value={options.includes(target) ? target : undefined} disabled={busy}
                onChange={event => {setTarget(event.target.value); setError('');}}>
                {options.map(folder => <option key={folder} value={folder}>{folder || `${collection === 'projects' ? 'Project' : 'File'} templates (root)`}</option>)}
            </select>
        </label>
        {!options.length && <p className="muted">No matching folders.</p>}
        <p className="muted">{target ? `${target}/` : ''}{node.path.split('/').at(-1)}</p>
        {error && <p className="form-error" role="alert">{error}</p>}
        <footer className="dialog-footer"><button className="secondary-button" disabled={busy} onClick={onClose}>Cancel</button>
            <button className="primary-button" disabled={busy || target === parent || !options.includes(target)} onClick={() => void onMove(target).then(onClose).catch(reason => setError(String(reason)))}>{busy ? 'Moving…' : 'Move'}</button></footer>
    </Modal>;
}
