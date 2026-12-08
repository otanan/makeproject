import type {PointerEvent as ReactPointerEvent} from 'react';

export function Splitter({label, direction = 'vertical', value, onChange, min, max, percentage = false, reverse = false, fitPanel = false}: {
    label: string; direction?: 'vertical' | 'horizontal'; value: number; onChange: (value: number) => void;
    min: number; max: number; percentage?: boolean; reverse?: boolean; fitPanel?: boolean;
}) {
    const vertical = direction === 'vertical';
    const bounds = (element: HTMLDivElement) => {
        const parent = element.parentElement!.getBoundingClientRect();
        return fitPanel ? {
            value: element.getBoundingClientRect().left - parent.left,
            max: Math.max(min, Math.min(max, parent.width * .6, parent.width - 180)),
        } : {value, max};
    };
    const pointer = (event: ReactPointerEvent<HTMLDivElement>) => {
        event.preventDefault();
        event.currentTarget.setPointerCapture(event.pointerId);
        const element = event.currentTarget;
        const start = vertical ? event.clientX : event.clientY;
        const dimension = vertical ? element.parentElement!.clientWidth : element.parentElement!.clientHeight;
        const initial = bounds(element);
        const move = (next: PointerEvent) => {
            const delta = ((vertical ? next.clientX : next.clientY) - start) * (reverse ? -1 : 1);
            onChange(Math.min(initial.max, Math.max(min, initial.value + (percentage ? delta / dimension * 100 : delta))));
        };
        const stop = () => {
            element.removeEventListener('pointermove', move);
            element.removeEventListener('pointerup', stop);
            element.removeEventListener('pointercancel', stop);
            document.body.classList.remove('resizing', vertical ? 'resizing-x' : 'resizing-y');
        };
        element.addEventListener('pointermove', move);
        element.addEventListener('pointerup', stop);
        element.addEventListener('pointercancel', stop);
        document.body.classList.add('resizing', vertical ? 'resizing-x' : 'resizing-y');
    };
    return <div className={`splitter ${direction}`} data-testid={`splitter-${label.toLowerCase().replaceAll(' ', '-')}`} role="separator" tabIndex={0}
        aria-label={label} aria-orientation={direction} aria-valuenow={Math.round(value)} aria-valuemin={min} aria-valuemax={max}
        onPointerDown={pointer} onKeyDown={event => {
            const negative = vertical ? 'ArrowLeft' : 'ArrowUp';
            const positive = vertical ? 'ArrowRight' : 'ArrowDown';
            if (event.key === negative || event.key === positive) {
                event.preventDefault();
                const step = percentage ? 2 : 16;
                const current = bounds(event.currentTarget);
                onChange(Math.min(current.max, Math.max(min, current.value + step * (event.key === positive ? 1 : -1) * (reverse ? -1 : 1))));
            }
        }} />;
}
