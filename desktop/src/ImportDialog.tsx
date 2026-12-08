import {useRef, useState} from 'react';
import {ConflictChoices} from './ConflictChoices';
import {Modal} from './Modal';
import type {ImportChoice, ImportOperation, ImportReview} from './serviceTypes';
import './output.css';

const IMPORT_OPTIONS = [
    {value: 'keep-both', label: 'Keep both'},
    {value: 'overwrite', label: 'Overwrite'},
] as const;

export function ImportDialog({operation, review, onCancel, onConfirm}: {
    operation: ImportOperation;
    review: ImportReview;
    onCancel: () => void;
    onConfirm: (choices: Record<string, ImportChoice>) => Promise<void>;
}) {
    const [choices, setChoices] = useState<Record<string, ImportChoice>>({});
    const [submitting, setSubmitting] = useState(false);
    const [error, setError] = useState('');
    const committing = useRef(false);
    const single = review.conflicts.length === 1 ? review.conflicts[0] : null;
    const destination = `${operation.collection === 'files' ? 'File templates' : 'Project templates'}${operation.targetFolder ? ` / ${operation.targetFolder}` : ''}`;
    const confirm = async (decisions: Record<string, ImportChoice>) => {
        if (committing.current) return;
        committing.current = true;
        setSubmitting(true);
        setError('');
        try {await onConfirm(decisions);}
        catch (reason) {setError(reason instanceof Error ? reason.message : String(reason));}
        finally {committing.current = false; setSubmitting(false);}
    };
    return <Modal title={single ? 'Name already exists' : 'Import conflicts'} onClose={onCancel} wide={!single} busy={submitting}>
        <p className="dialog-intro">{single ? single.incomingDuplicate
            ? <>More than one incoming item is named <strong className="import-conflict-name">{single.path}</strong>.</>
            : <><strong className="import-conflict-name">{single.existingPath || single.path}</strong> already exists in {operation.collection === 'files' ? 'File templates' : 'Project templates'}.</>
            : 'Choose what to do with names that already exist. Nothing will be imported until you continue.'}</p>
        <p className="output-selection">{destination}</p>
        <section className="output-conflicts" aria-label="Existing files">
            {(!single || single.canOverwrite) ? <p className="muted">Overwrite replaces the existing file and any unsaved edits to it. Keep both imports a copy with a new name.</p>
                : <p className="muted">{single.incomingDuplicate ? 'Keep both gives each incoming item a separate name and preserves any existing files.' : single.incomingKind === 'folder' && single.existingKind === 'folder'
                    ? 'A folder already uses this name. Keep both imports the folder and its contents with a new name.'
                    : `An existing ${single.existingKind} uses this name. Keep both imports the item with a new name.`}</p>}
            {!single && <ConflictChoices conflicts={review.conflicts} choices={choices} onChange={setChoices}
                options={IMPORT_OPTIONS} bulkOptions={IMPORT_OPTIONS} disabled={submitting} />}
        </section>
        {error && <p className="form-error" role="alert">{error}</p>}
        <footer className="dialog-footer">
            <button className="secondary-button" data-autofocus disabled={submitting} onClick={onCancel}>Cancel</button>
            {single ? <>
                <button className={single.canOverwrite ? 'secondary-button' : 'primary-button'} disabled={submitting}
                    onClick={() => void confirm({[single.path]: 'keep-both'})}>Keep both</button>
                {single.canOverwrite && <button className="primary-button" disabled={submitting}
                    onClick={() => void confirm({[single.path]: 'overwrite'})}>Overwrite</button>}
            </> : <button className="primary-button" disabled={submitting || !review.conflicts.every(item => choices[item.path])}
                onClick={() => void confirm(choices)}>{submitting ? 'Importing…' : 'Continue'}</button>}
        </footer>
    </Modal>;
}
