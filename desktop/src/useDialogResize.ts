import {useLayoutEffect, useRef} from 'react';
import type {KeyboardEvent, MouseEvent, PointerEvent, RefObject} from 'react';

type Axis = 'both' | 'width' | 'height';
interface Size {width: number; height: number;}
interface Drag {pointer: number; x: number; y: number; size: Size; axis: Axis;}

/** Resize from a stable top-left corner; remember dimensions, not screen position. */
export function useDialogResize(ref: RefObject<HTMLDialogElement | null>, storageKey?: string) {
    const drag = useRef<Drag | null>(null);
    const bounds = () => ({width: Math.max(1, window.innerWidth - 40), height: Math.max(1, window.innerHeight - 60)});
    const clamp = (size: Size): Size => {
        const max = bounds();
        return {
            width: Math.min(max.width, Math.max(Math.min(640, max.width), size.width)),
            height: Math.min(max.height, Math.max(Math.min(420, max.height), size.height)),
        };
    };
    const apply = (size: Size, fitWindow = false) => {
        const element = ref.current;
        if (!element) return;
        const next = clamp(size);
        if (element.style.left) {
            const left = parseFloat(element.style.left);
            const top = parseFloat(element.style.top);
            if (fitWindow) {
                // Reposition only if the app window becomes smaller.
                element.style.left = `${Math.max(20, Math.min(left, window.innerWidth - next.width - 20))}px`;
                element.style.top = `${Math.max(30, Math.min(top, window.innerHeight - next.height - 30))}px`;
            } else {
                next.width = Math.min(next.width, window.innerWidth - left - 20);
                next.height = Math.min(next.height, window.innerHeight - top - 30);
            }
        }
        element.style.width = `${next.width}px`;
        element.style.height = `${next.height}px`;
    };
    const remember = () => {
        if (!storageKey || !ref.current) return;
        const {width, height} = ref.current.getBoundingClientRect();
        try {localStorage.setItem(storageKey, JSON.stringify({width, height}));} catch { /* Storage may be unavailable. */ }
    };
    const anchor = () => {
        const element = ref.current!;
        const rect = element.getBoundingClientRect();
        element.style.margin = '0';
        element.style.left = `${rect.left}px`;
        element.style.top = `${rect.top}px`;
        return {width: rect.width, height: rect.height};
    };
    useLayoutEffect(() => {
        if (!storageKey) return;
        let size = {width: 900, height: 680};
        try {
            const saved = JSON.parse(localStorage.getItem(storageKey) || 'null');
            if (saved && Number.isFinite(saved.width) && Number.isFinite(saved.height)) size = saved;
        } catch { /* Use the default if saved dimensions are invalid. */ }
        apply(size);
        const fit = () => {
            if (ref.current) apply({width: parseFloat(ref.current.style.width), height: parseFloat(ref.current.style.height)}, true);
        };
        window.addEventListener('resize', fit);
        return () => window.removeEventListener('resize', fit);
    }, [storageKey]);
    const handlers = (axis: Axis) => ({
        onPointerDown: (event: PointerEvent<HTMLButtonElement>) => {
            if (event.button !== 0 || !ref.current) return;
            event.preventDefault();
            event.stopPropagation();
            event.currentTarget.focus();
            drag.current = {pointer: event.pointerId, x: event.clientX, y: event.clientY, size: anchor(), axis};
            event.currentTarget.setPointerCapture(event.pointerId);
        },
        onPointerMove: (event: PointerEvent<HTMLButtonElement>) => {
            const active = drag.current;
            if (!active || active.pointer !== event.pointerId) return;
            apply({
                width: active.size.width + (active.axis === 'height' ? 0 : event.clientX - active.x),
                height: active.size.height + (active.axis === 'width' ? 0 : event.clientY - active.y),
            });
        },
        onLostPointerCapture: () => {if (drag.current) {drag.current = null; remember();}},
        onPointerUp: (event: PointerEvent<HTMLButtonElement>) => {
            if (drag.current?.pointer !== event.pointerId) return;
            drag.current = null;
            event.currentTarget.releasePointerCapture(event.pointerId);
            remember();
        },
        onKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => {
            const horizontal = event.key === 'ArrowLeft' || event.key === 'ArrowRight';
            const vertical = event.key === 'ArrowUp' || event.key === 'ArrowDown';
            if (!ref.current || (!horizontal && !vertical) || (axis === 'width' && vertical) || (axis === 'height' && horizontal)) return;
            event.preventDefault();
            event.stopPropagation();
            const size = anchor();
            const amount = (event.shiftKey ? 1 : 20) * (event.key === 'ArrowLeft' || event.key === 'ArrowUp' ? -1 : 1);
            apply({width: size.width + (horizontal ? amount : 0), height: size.height + (vertical ? amount : 0)});
            remember();
        },
        onClick: (event: MouseEvent) => event.stopPropagation(),
    });
    return handlers;
}
