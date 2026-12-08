import {useEffect, useRef, useState} from 'react';
import {libraryRequest, chooseDirectory, isDesktop} from './bridge';
import {Modal} from './Modal';
import {ConflictChoices} from './ConflictChoices';
import type {Collection, OutputChoice, OutputStatus} from './serviceTypes';
import type {PreviewError, PreviewRequest, Workspace} from './types';
import './output.css';

export type OutputSelection =
    | {kind: 'generate'; request: PreviewRequest; path?: string; fileTemplate?: string}
    | {kind: 'export'; workspace: Workspace; collection: Collection; path: string};

export function OutputDialog({selection, initialDestination, onDestination, onClose, onComplete, onErrorLocation, locationToken = ''}: {
    locationToken?: string;
    selection: OutputSelection;
    initialDestination: string;
    onDestination: (path: string) => void;
    onClose: () => void;
    onComplete: (result: OutputStatus) => void;
    onErrorLocation: (error: PreviewError) => void;
}) {
    const [destination, setDestination] = useState(initialDestination);
    const [outputName, setOutputName] = useState(selection.kind === 'generate' ? selection.fileTemplate?.split('/').at(-1) || '' : '');
    const [job, setJob] = useState<OutputStatus | null>(null);
    const [choices, setChoices] = useState<Record<string, OutputChoice>>({});
    const [transportError, setTransportError] = useState('');
    const [submitting, setSubmitting] = useState(false);
    const [cancelling, setCancelling] = useState(false);
    const [retry, setRetry] = useState(0);
    const operation = useRef(false);
    const done = useRef(false);
    const mounted = useRef(true);
    const jobRef = useRef<OutputStatus | null>(null);
    const callbacks = useRef({onComplete, onClose});
    callbacks.current = {onComplete, onClose};
    const exporting = selection.kind === 'export';
    const standalone = selection.kind === 'generate' ? selection.fileTemplate : undefined;
    const title = exporting ? 'Export template' : standalone ? 'Generate file' : selection.path ? 'Generate selection' : 'Generate project';
    const active = job?.state === 'rendering' || job?.state === 'writing';
    const error = job?.error;
    const needsChoices = job?.state === 'review' && job.conflicts.length > 0;
    const accept = (next: OutputStatus) => {
        const previous = jobRef.current;
        const order = {rendering: 0, review: 1, writing: 2, complete: 3, cancelled: 3, error: 3};
        if (previous?.jobId === next.jobId && order[next.state] < order[previous.state]) return;
        jobRef.current = next;
        if (mounted.current) setJob(next);
        if (next.state === 'complete' && !done.current) {
            done.current = true;
            if (mounted.current) callbacks.current.onComplete(next);
        }
    };
    useEffect(() => {
        mounted.current = true;
        return () => {
            mounted.current = false;
            const current = jobRef.current;
            if (current && ['rendering', 'review', 'writing'].includes(current.state)) {
                void libraryRequest({action: 'output_cancel', jobId: current.jobId}).catch(() => {});
            }
        };
    }, []);
    // Only one status request at a time; a blocked transport cannot accumulate polls.
    useEffect(() => {
        if (!job || !active || transportError) return;
        let stopped = false;
        let timer: ReturnType<typeof setTimeout>;
        const poll = async () => {
            try {
                const next = await libraryRequest<OutputStatus>({action: 'output_status', jobId: job.jobId});
                if (!stopped) {
                    accept(next);
                    if (next.state === 'rendering' || next.state === 'writing') timer = setTimeout(() => void poll(), 180);
                }
            } catch (error) {if (!stopped) setTransportError(String(error));}
        };
        timer = setTimeout(() => void poll(), 100);
        return () => {stopped = true; clearTimeout(timer);};
    }, [job?.jobId, job?.state, active, transportError, retry]);
    const commit = async (current: OutputStatus, decisions: Record<string, OutputChoice>) => {
        if (operation.current) return;
        operation.current = true; setSubmitting(true); setTransportError('');
        try {accept(await libraryRequest<OutputStatus>({action: 'output_commit', expectedLocation: locationToken, jobId: current.jobId, choices: decisions}));}
        catch (error) {
            // A lost response can follow a successful publication. Query the same
            // job, never start a second generation or blindly repeat its writes.
            try {
                const next = await libraryRequest<OutputStatus>({action: 'output_status', jobId: current.jobId});
                accept(next);
                if (next.state === 'review' || next.state === 'rendering') setTransportError(error instanceof Error ? error.message : String(error));
            }
            catch {setTransportError(String(error));}
        } finally {operation.current = false; if (mounted.current) setSubmitting(false);}
    };
    useEffect(() => {
        if (job?.state === 'review' && !job.conflicts.length && !transportError && !cancelling) void commit(job, {});
    }, [job?.jobId, job?.state, transportError, cancelling]);
    const start = async () => {
        if (operation.current) return;
        operation.current = true; setSubmitting(true); setTransportError(''); setJob(null); setChoices({});
        try {
            const path = destination.trim();
            onDestination(path);
            const next = await libraryRequest<OutputStatus>(selection.kind === 'export'
                ? {action: 'export_start', expectedLocation: locationToken, workspace: selection.workspace, collection: selection.collection, path: selection.path, destination: path}
                : {action: 'generation_start', expectedLocation: locationToken, request: selection.request, selectedPath: selection.path, destination: path,
                    fileTemplate: standalone ? {path: standalone, outputName: outputName.trim()} : undefined});
            accept(next);
        } catch (error) {setTransportError(error instanceof Error ? error.message : String(error));}
        finally {operation.current = false; if (mounted.current) setSubmitting(false);}
    };
    const cancel = async () => {
        if (operation.current || cancelling) return;
        if (!job || ['cancelled', 'error', 'complete'].includes(job.state)) {onClose(); return;}
        setCancelling(true); setTransportError('');
        try {
            const next = await libraryRequest<OutputStatus>({action: 'output_cancel', jobId: job.jobId});
            accept(next);
            if (next.state === 'cancelled' || next.state === 'error') onClose();
        } catch (error) {setTransportError(String(error)); setCancelling(false);}
    };
    useEffect(() => {if (job?.state === 'cancelled' && cancelling) onClose();}, [job?.state, cancelling]);
    const retryStatus = async () => {
        setTransportError('');
        if (!job) return;
        try {accept(await libraryRequest<OutputStatus>({action: 'output_status', jobId: job.jobId})); setRetry(value => value + 1);}
        catch (error) {setTransportError(String(error));}
    };
    return <Modal title={title} onClose={() => void cancel()} wide busy={submitting || cancelling}>
        <p className="dialog-intro">{exporting ? 'Export a copy of the template source, including your current edits.' : 'Generate from the current templates and Details values.'}</p>
        {selection.path && <p className="output-selection">{selection.path}</p>}
        {standalone && <><p className="output-selection">{standalone}</p><label className="name-label">File name<input data-autofocus aria-label="Output file name" value={outputName} disabled={!!job || submitting} onChange={event => setOutputName(event.target.value)} /></label></>}
        <label className="name-label">Destination folder<div className="destination-control"><input data-autofocus aria-label="Destination folder" placeholder="/Users/you/Documents" value={destination} disabled={!!job || submitting} onChange={event => setDestination(event.target.value)} />{isDesktop && <button className="secondary-button" disabled={!!job || submitting} onClick={() => void chooseDirectory().then(path => {if (path) setDestination(path);}).catch(error => setTransportError(String(error)))}>Choose…</button>}</div></label>
        {!job && <p className="muted">Existing folders are merged. You’ll choose how to handle any files that already exist.</p>}
        {active && <div className="output-progress" role="status"><span>{cancelling ? 'Cancelling and restoring existing files…' : job.state === 'rendering' ? exporting ? 'Preparing export…' : 'Rendering templates…' : `Writing files · ${job.progress.completed} of ${job.progress.total}`}</span><progress aria-label="Output progress" max={Math.max(1, job.progress.total)} value={job.state === 'writing' ? job.progress.completed : undefined} /></div>}
        {needsChoices && <section className="output-conflicts" aria-label="Existing files">
            <h3>Some names already exist</h3><p className="muted">Choose for each item. Keep both creates a new name; skip preserves the existing item.</p>
            <ConflictChoices conflicts={job.conflicts} choices={choices} onChange={setChoices} disabled={submitting || cancelling}
                options={[{value: 'skip', label: 'Skip'}, {value: 'keep-both', label: 'Keep both'}, {value: 'overwrite', label: 'Replace existing file'}]}
                bulkOptions={[{value: 'skip', label: 'Skip'}, {value: 'keep-both', label: 'Keep both'}]} />
        </section>}
        {error && (error.line || error.template_name ? <button className="error-link" onClick={() => onErrorLocation(error)}>{error.message} ↗</button> : <p className="form-error" role="alert">{error.message}</p>)}
        {transportError && <p className="form-error" role="alert">{transportError}{job && <> <button className="text-button" onClick={() => void retryStatus()}>Check status</button></>}</p>}
        <footer className="dialog-footer"><button className="secondary-button" disabled={submitting || cancelling} onClick={() => void cancel()}>{cancelling ? 'Cancelling…' : error ? 'Close' : 'Cancel'}</button>{needsChoices ? <button className="primary-button" disabled={submitting || cancelling || !job.conflicts.every(item => choices[item.path])} onClick={() => void commit(job, choices)}>Continue</button> : !job && <button className="primary-button" disabled={!destination.trim() || !!standalone && (!outputName.trim() || /[\\/]/.test(outputName)) || submitting} onClick={() => void start()}>{submitting ? 'Preparing…' : exporting ? 'Export' : 'Generate'}</button>}</footer>
    </Modal>;
}
