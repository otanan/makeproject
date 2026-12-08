import {useState} from 'react';
import {Modal} from './Modal';
import type {MigrationStatus} from './serviceTypes';

interface MigrationDialogProps {
    status: MigrationStatus;
    busy: boolean;
    error: string;
    onMigrate: (source: 'lab' | 'pyqt' | 'fresh', fingerprint?: string) => Promise<void>;
    onRetry: () => Promise<void>;
    onQuit: () => void;
}

export function MigrationDialog({status, busy, error, onMigrate, onRetry, onQuit}: MigrationDialogProps) {
    const [selected, setSelected] = useState<'lab' | 'pyqt' | 'fresh'>(() => {
        const recommended = status.candidates.find(item => item.id === status.recommended && !item.error);
        return recommended?.id || status.candidates.find(item => !item.error)?.id
            || status.candidates.find(item => item.id === status.recommended)?.id || status.candidates[0]?.id || 'fresh';
    });
    const candidate = status.candidates.find(item => item.id === selected);
    const canContinue = selected === 'fresh' || !!candidate && !candidate.error;
    return <Modal title="Welcome to MakeProject 3" onClose={onQuit} dismissible={false} busy={busy} className="migration-dialog" wide>
        <p className="dialog-intro">Choose the library you want to continue using. MakeProject copies your templates and settings into one library folder and keeps the originals in place.</p>
        <fieldset className="migration-options" disabled={busy}>
            <legend>Start with</legend>
            {status.candidates.map(item => <label key={item.id} className={`migration-option ${selected === item.id ? 'selected' : ''}`}>
                <input type="radio" name="migration-source" value={item.id} checked={selected === item.id} onChange={() => setSelected(item.id)} disabled={!!item.error} />
                <span className="migration-option-content">
                    <strong>{item.label}{status.recommended === item.id && !item.error && <span className="migration-recommended">Recommended</span>}</strong>
                    <span>{item.projects} project templates · {item.files} file templates · {item.tokens} custom tokens</span>
                    {Object.entries(item.paths).map(([label, path]) => <span className="migration-path" key={label}><span>{label.replaceAll('_', ' ')}</span><code>{path}</code></span>)}
                    {item.error && <span className="form-error">{item.error}</span>}
                    {item.warnings.map(warning => <span className="migration-warning" key={warning}>{warning}</span>)}
                </span>
            </label>)}
            <label className={`migration-option ${selected === 'fresh' ? 'selected' : ''}`}>
                <input type="radio" name="migration-source" value="fresh" checked={selected === 'fresh'} onChange={() => setSelected('fresh')} />
                <span className="migration-option-content"><strong>Start a new library</strong><span>Use the included examples. Your existing libraries stay in place.</span></span>
            </label>
        </fieldset>
        <p className="migration-destination">New library folder<code>{status.destination}</code><span>You can move this folder later in Settings → Library.</span></p>
        {error && <p className="form-error" role="alert">{error}</p>}
        <footer className="dialog-footer">
            <button className="text-button" disabled={busy} onClick={() => void onRetry().catch(() => {})}>Retry scan</button>
            <button className="secondary-button" disabled={busy} onClick={onQuit}>Quit</button>
            <button className="primary-button" disabled={busy || !canContinue} onClick={() => void onMigrate(selected, candidate?.fingerprint).catch(() => {})}>{busy ? 'Preparing library…' : selected === 'fresh' ? 'Create library' : 'Copy and continue'}</button>
        </footer>
    </Modal>;
}
