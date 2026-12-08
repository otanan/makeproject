import {useEffect, useRef, useState} from 'react';
import {updateController, type UpdateController, type UpdateStatus} from './updaterBridge';
import './updater.css';

export interface UpdatePanelProps {
    onInstall: () => Promise<void>;
    blockedReason?: string;
    autoCheck?: boolean;
    controller?: UpdateController;
}

const headlines: Record<UpdateStatus['phase'], string> = {
    unconfigured: 'Updates are not configured', idle: 'Check for a new release', checking: 'Checking for updates…',
    current: 'MakeProject is up to date', available: 'A new release is available', downloading: 'Downloading update…',
    ready: 'Ready to install', installing: 'Installing update…', restarting: 'Restarting MakeProject…', error: 'Update needs attention',
};

/** The installation callback belongs to App's Save / Discard / Cancel workflow. */
export function UpdatePanel({onInstall, blockedReason, autoCheck = false, controller = updateController}: UpdatePanelProps) {
    const [status, setStatus] = useState<UpdateStatus | null>(null);
    const [error, setError] = useState('');
    const [submitting, setSubmitting] = useState(false);
    const alive = useRef(true);
    const actionEpoch = useRef(0);
    useEffect(() => {
        alive.current = true;
        let stopped = false;
        let unlisten: (() => void) | undefined;
        void (async () => {
            const stop = await controller.subscribe(value => {if (!stopped) setStatus(value);});
            if (stopped) {stop(); return;}
            unlisten = stop;
            const value = await controller.status();
            if (stopped) return;
            setStatus(value);
            if (autoCheck && value.configured && ['idle', 'current', 'error'].includes(value.phase)) {
                const checked = await controller.check();
                if (!stopped) setStatus(checked);
            }
        })().catch(reason => {if (!stopped) setError(String(reason));});
        return () => {stopped = true; alive.current = false; unlisten?.();};
    }, [autoCheck, controller]);
    const run = async (operation: () => Promise<UpdateStatus | void>) => {
        if (submitting) return;
        const epoch = ++actionEpoch.current;
        setSubmitting(true); setError('');
        try {
            const value = await operation();
            if (value && alive.current && actionEpoch.current === epoch) setStatus(value);
        } catch (reason) {
            if (alive.current && actionEpoch.current === epoch) setError(String(reason));
        } finally {
            if (alive.current && actionEpoch.current === epoch) setSubmitting(false);
        }
    };
    const cancel = async () => {
        const epoch = ++actionEpoch.current;
        setError(''); setSubmitting(false);
        try {
            const value = await controller.cancel();
            if (alive.current && actionEpoch.current === epoch) setStatus(value);
        } catch (reason) {
            if (alive.current && actionEpoch.current === epoch) setError(String(reason));
        }
    };
    if (!status) return <div className="update-panel" aria-busy="true"><p role="status">Loading update status…</p>{error && <p className="form-error" role="alert">{error}</p>}</div>;
    const transferring = ['checking', 'downloading'].includes(status.phase);
    const installing = ['installing', 'restarting'].includes(status.phase);
    const progress = status.totalBytes ? Math.min(1, status.downloadedBytes / status.totalBytes) : undefined;
    const megabytes = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(1)} MB`;
    return <section className="update-panel" aria-label="Application updates">
        <div className="update-version"><span>MakeProject</span><span>Installed {status.currentVersion}</span></div>
        <div className="update-summary" role="status" aria-live="polite">
            <h3>{headlines[status.phase]}</h3>
            {status.message && <p>{status.message}</p>}
        </div>
        {status.version && <div className="update-release">
            <header><h3>Version {status.version}</h3>{status.publishedAt && <time dateTime={status.publishedAt}>{status.publishedAt.split(/[T ]/)[0]}</time>}</header>
            {status.notes ? <div className="update-notes" aria-label="New release notes" tabIndex={0}>{status.notes}</div>
                : <p className="muted">No release notes were provided for this version.</p>}
        </div>}
        {status.phase === 'downloading' && <div className="update-progress">
            <progress aria-label="Update download" max={1} value={progress} />
            <span>{megabytes(status.downloadedBytes)}{status.totalBytes ? ` of ${megabytes(status.totalBytes)}` : ''}</span>
        </div>}
        {status.backupPath && <p className="update-backup">Previous app retained at <code>{status.backupPath}</code></p>}
        {error && <p className="form-error" role="alert">{error}</p>}
        {status.phase === 'ready' && blockedReason && <p className="update-blocked">{blockedReason}</p>}
        <div className="update-actions">
            {transferring ? <button type="button" onClick={() => void cancel()}>Cancel</button>
                : status.configured && !installing && <button type="button" disabled={submitting} onClick={() => void run(controller.check)}>Check again</button>}
            {status.phase === 'available' && <button type="button" className="primary-button" disabled={submitting} onClick={() => void run(controller.download)}>Download update</button>}
            {status.phase === 'ready' && <button type="button" className="primary-button" disabled={submitting || !!blockedReason} onClick={() => void run(onInstall)}>Install and restart…</button>}
        </div>
        {status.configured && <p className="update-footnote">Downloads are verified before installation. Your previous app is retained for recovery.</p>}
    </section>;
}
