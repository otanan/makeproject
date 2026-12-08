import {useEffect, useRef} from 'react';
import dialogPolyfill from 'dialog-polyfill';
import 'dialog-polyfill/dist/dialog-polyfill.css';
import type {ReactNode} from 'react';
import {Icon} from './icons';
import {useDialogResize} from './useDialogResize';
import './resizable-dialog.css';

interface ModalProps {
    title: string;
    children: ReactNode;
    onClose: () => void;
    wide?: boolean;
    className?: string;
    busy?: boolean;
    resizeStorageKey?: string;
    dismissible?: boolean;
}

export function Modal({title, children, onClose, wide = false, className = '', busy = false, resizeStorageKey, dismissible = true}: ModalProps) {
    const ref = useRef<HTMLDialogElement>(null);
    const resizeHandlers = useDialogResize(ref, resizeStorageKey);
    useEffect(() => {
        const element = ref.current;
        if (element) {
            dialogPolyfill.registerDialog(element);
            element.showModal();
        }
        // React autofocus runs while a freshly mounted dialog is still closed.
        // Focus/select only once, so returning from a picker never replaces a name.
        const field = element?.querySelector<HTMLElement>('[data-autofocus]');
        field?.focus();
        if (field instanceof HTMLInputElement && field.hasAttribute('data-select-name')) {
            const dot = field.dataset.selectName === 'stem' ? field.value.lastIndexOf('.') : -1;
            field.setSelectionRange(0, dot > 0 ? dot : field.value.length);
        }
        return () => element?.close();
    }, []);
    const dismiss = () => {if (!busy && dismissible) onClose();};
    return <dialog ref={ref} aria-label={title} className={`${wide ? 'wide-dialog' : ''} ${resizeStorageKey ? 'resizable-dialog' : ''} ${className}`.trim()}
        onCancel={event => {event.preventDefault(); dismiss();}}
        onClick={event => {if (event.target === event.currentTarget) dismiss();}}>
        <div className="dialog-inner">
            <header className="dialog-heading"><h2>{title}</h2>{dismissible && <button className="icon-button" aria-label="Close dialog" disabled={busy} onClick={dismiss}><Icon name="close" /></button>}</header>
            {children}
        </div>
        {resizeStorageKey && (['width', 'height', 'both'] as const).map(axis => <button key={axis} type="button"
            className={`dialog-resize-handle dialog-resize-${axis}`} aria-label={`Resize ${title}${axis === 'both' ? '' : ` ${axis}`}`}
            title="Drag to resize, or use arrow keys when focused" {...resizeHandlers(axis)}>
            {axis === 'both' && <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2 10L10 2M6 10L10 6" fill="none" stroke="currentColor" /></svg>}
        </button>)}
    </dialog>;
}
