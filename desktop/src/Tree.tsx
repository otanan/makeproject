import {memo, useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import type {DragEvent, KeyboardEvent, MouseEvent, PointerEvent as ReactPointerEvent} from 'react';
import type {Collection} from './serviceTypes';
import type {TreeNode} from './types';
import {isDesktop} from './bridge';
import {Icon} from './icons';
import './treeManagement.css';

export type TreeAction = 'new-file' | 'new-folder' | 'rename' | 'duplicate' | 'delete' | 'import-files' | 'import-folder' | 'reveal' | 'export' | 'generate-file' | 'move-to';

interface TreeProps {
    nodes: TreeNode[];
    selected?: string;
    onSelect: (node: TreeNode) => void;
    label: string;
    search?: string;
    initialExpanded?: string[];
    closedPaths?: string[];
    onClosedChange?: (paths: string[]) => void;
    onMove?: (source: string, targetFolder: string) => void;
    collection?: Collection;
    onAction?: (action: TreeAction, node: TreeNode | null) => void;
    disabled?: boolean;
    onExternalDrop?: (transfer: DataTransfer, targetFolder: string) => void;
    externalDragging?: boolean;
    externalDropTarget?: string | null;
}

interface Row {
    node: TreeNode;
    depth: number;
    continuation: boolean[];
    last: boolean;
    empty?: boolean;
    parent?: string;
}

interface InternalDrag {
    collection: Collection;
    path: string;
}

interface PointerGesture {
    pointerId: number;
    node: TreeNode;
    startX: number;
    startY: number;
    x: number;
    y: number;
    dragging: boolean;
}

interface MenuState {
    node: TreeNode | null;
    x: number;
    y: number;
    origin: HTMLElement;
}

const DRAG_TYPE = 'application/x-makeproject-library-entry';
const DRAG_EVENT = 'makeproject:library-drag';
let activeDrag: InternalDrag | null = null;

function setActiveDrag(drag: InternalDrag | null) {
    activeDrag = drag;
    window.dispatchEvent(new CustomEvent(DRAG_EVENT));
}

function parentPath(path: string) {
    const slash = path.lastIndexOf('/');
    return slash < 0 ? '' : path.slice(0, slash);
}

function isInside(path: string, folder: string) {
    return path === folder || path.startsWith(`${folder}/`);
}

function ContextMenu({menu, collection, onAction, onClose}: {
    menu: MenuState;
    collection?: Collection;
    onAction: (action: TreeAction, node: TreeNode | null) => void;
    onClose: (restoreFocus?: boolean) => void;
}) {
    const ref = useRef<HTMLDivElement>(null);
    const anchorBounds = useRef<DOMRect | null>(null);
    const actions: Array<{action: TreeAction; label: string; separated?: boolean; shortcut?: string}> = collection ? [
        {action: 'new-file', label: collection === 'projects' ? 'New project template…' : 'New file template…'},
        {action: 'new-folder', label: 'New folder…'},
        {action: 'import-files', label: 'Import files…', separated: true},
        {action: 'import-folder', label: 'Import folder…'},
        ...(menu.node ? [
            {action: 'rename' as const, label: 'Rename…', separated: true, shortcut: 'F2'},
            {action: 'duplicate' as const, label: 'Duplicate…'},
            {action: 'move-to' as const, label: 'Move to…'},
            {action: 'export' as const, label: 'Export source…'},
            ...(collection === 'files' && menu.node.kind === 'file' ? [{action: 'generate-file' as const, label: 'Generate file…'}] : []),
            {action: 'delete' as const, label: 'Delete…'},
        ] : []),
        ...(isDesktop ? [{action: 'reveal' as const, label: 'Reveal in Finder', separated: true}] : []),
    ] : [{action: 'export', label: menu.node ? 'Generate selection…' : 'Generate project…'}];
    useLayoutEffect(() => {
        const element = ref.current!;
        anchorBounds.current = menu.origin.getBoundingClientRect();
        const bounds = element.getBoundingClientRect();
        element.style.left = `${Math.max(8, Math.min(menu.x, window.innerWidth - bounds.width - 8))}px`;
        element.style.top = `${Math.max(8, Math.min(menu.y, window.innerHeight - bounds.height - 8))}px`;
        element.querySelector<HTMLButtonElement>('button')?.focus({preventScroll: true});
    }, [menu]);
    useEffect(() => {
        const dismiss = (event: Event) => {
            if (!ref.current?.contains(event.target as Node)) onClose();
        };
        const dismissOnScroll = (event: Event) => {
            // Editor previews can scroll as an asynchronous render finishes.
            // A scroll queued before right-click may also arrive after the menu
            // opens. Only actual movement of its anchor invalidates its position.
            const target = event.target as Node | null;
            if (!target?.contains(menu.origin)) return;
            const original = anchorBounds.current;
            const current = menu.origin.getBoundingClientRect();
            if (!menu.origin.isConnected || !original || current.top !== original.top || current.left !== original.left || current.width !== original.width || current.height !== original.height) onClose();
        };
        const dismissOnResize = () => onClose();
        document.addEventListener('pointerdown', dismiss, true);
        document.addEventListener('scroll', dismissOnScroll, true);
        window.addEventListener('resize', dismissOnResize);
        return () => {
            document.removeEventListener('pointerdown', dismiss, true);
            document.removeEventListener('scroll', dismissOnScroll, true);
            window.removeEventListener('resize', dismissOnResize);
        };
    }, [menu, onClose]);
    return createPortal(<div ref={ref} role="menu" aria-label={collection ? "Library actions" : "Generated file actions"} className="tree-context-menu" style={{left: menu.x, top: menu.y}}
        onContextMenu={event => event.preventDefault()}
        onKeyDown={event => {
            const buttons = [...ref.current!.querySelectorAll<HTMLButtonElement>('button')];
            const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
            if (event.key === 'Escape' || event.key === 'Tab') {event.preventDefault(); onClose(true);}
            else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                event.preventDefault();
                const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length;
                buttons[next]?.focus();
            }
        }}>
        {actions.map(item => <button key={item.action} type="button" role="menuitem" aria-label={item.label} aria-keyshortcuts={item.shortcut} className={`${item.separated ? 'menu-separated' : ''} ${item.action === 'delete' ? 'menu-delete' : ''}`}
            onClick={() => {onClose(); onAction(item.action, menu.node);}}>
            <span>{item.label}</span>{item.shortcut && <span className="menu-shortcut">{item.shortcut}</span>}
        </button>)}
    </div>, document.body);
}

export const Tree = memo(function Tree({nodes, selected, onSelect, label, search = '', initialExpanded, closedPaths, onClosedChange, onMove, collection, onAction, disabled = false, onExternalDrop, externalDragging = false, externalDropTarget = null}: TreeProps) {
    const [localClosed, setLocalClosed] = useState<Set<string>>(() => {
        if (!initialExpanded) return new Set();
        const result = new Set<string>();
        const collect = (items: TreeNode[]) => items.forEach(node => {
            if (node.kind === 'folder' && !initialExpanded.includes(node.path)) result.add(node.path);
            if (node.children) collect(node.children);
        });
        collect(nodes);
        return result;
    });
    const closed = useMemo(() => closedPaths ? new Set(closedPaths) : localClosed, [closedPaths, localClosed]);
    const closedRef = useRef(closed);
    closedRef.current = closed;
    const changeRef = useRef(onClosedChange);
    changeRef.current = onClosedChange;
    const updateClosed = (next: Set<string>) => {
        closedRef.current = next;
        setLocalClosed(next);
        changeRef.current?.([...next]);
    };
    const [dragTarget, setDragTarget] = useState<string | null>(null);
    const [drag, setDrag] = useState<InternalDrag | null>(null);
    const [browserDragging, setBrowserDragging] = useState(false);
    const [menu, setMenu] = useState<MenuState | null>(null);
    const lastClick = useRef<{path: string; time: number} | null>(null);
    const root = useRef<HTMLDivElement>(null);
    const gesture = useRef<PointerGesture | null>(null);
    const ghost = useRef<HTMLDivElement>(null);
    const scrollFrame = useRef(0);
    const suppressClickUntil = useRef(0);
    const [pointerSource, setPointerSource] = useState<TreeNode | null>(null);
    const previousPaths = useRef<Set<string> | null>(null);
    const query = search.trim().toLowerCase();
    const inventory = useMemo(() => {
        const byPath = new Map<string, TreeNode>();
        const counts = new Map<string, number>();
        const visit = (node: TreeNode): number => {
            byPath.set(node.path, node);
            const count = node.kind === 'file' ? 1 : (node.children || []).reduce((total, child) => total + visit(child), 0);
            counts.set(node.path, count);
            return count;
        };
        nodes.forEach(visit);
        return {byPath, counts};
    }, [nodes]);
    useEffect(() => {
        // Wait for the loaded library instead of expanding its entire initial
        // inventory. Later imports, creates and moves reveal their new entries.
        if (disabled) return;
        const current = new Set(inventory.byPath.keys());
        const previous = previousPaths.current;
        previousPaths.current = current;
        if (!previous) return;
        const reveal = new Set<string>();
        for (const path of current) {
            if (previous.has(path)) continue;
            let parent = parentPath(path);
            while (parent) {reveal.add(parent); parent = parentPath(parent);}
        }
        // An explicitly closed folder may have just been renamed or moved;
        // preserve that choice while revealing the destination's ancestors.
        for (const path of reveal) {
            if (!previous.has(path) && closedRef.current.has(path)) reveal.delete(path);
        }
        if ([...reveal].some(path => closedRef.current.has(path))) {
            const next = new Set(closedRef.current);
            reveal.forEach(path => next.delete(path));
            updateClosed(next);
        }
    }, [inventory, disabled]);
    const rows = useMemo(() => {
        const result: Row[] = [];
        const matches = new Map<string, boolean>();
        const matching = (node: TreeNode): boolean => {
            if (matches.has(node.path)) return matches.get(node.path)!;
            const match = !query || node.path.toLowerCase().includes(query) || !!node.children?.some(matching);
            matches.set(node.path, match);
            return match;
        };
        const visit = (items: TreeNode[], depth: number, continuation: boolean[], parent?: string) => {
            const visible = items.filter(matching);
            visible.forEach((node, index) => {
                const last = index === visible.length - 1;
                result.push({node, depth, continuation, last, parent});
                if (node.kind === 'folder' && (!closed.has(node.path) || query)) {
                    if (node.children?.length) visit(node.children, depth + 1, [...continuation, !last], node.path);
                    else if (!query) result.push({node: {name: 'Empty folder', path: `${node.path}/:empty`, kind: 'file'}, depth: depth + 1, continuation: [...continuation, !last], last: true, empty: true, parent: node.path});
                }
            });
        };
        visit(nodes, 0, []);
        return result;
    }, [nodes, closed, query]);
    const available = useMemo(() => rows.filter(row => !row.empty), [rows]);
    const selectedVisible = rows.some(row => row.node.path === selected);
    const dragging = !disabled && (!!drag || browserDragging || externalDragging);
    const target = !disabled ? externalDragging ? externalDropTarget : dragTarget : null;
    useEffect(() => {
        const update = () => {
            setDrag(activeDrag);
            setDragTarget(null);
            setBrowserDragging(false);
            setMenu(null);
            lastClick.current = null;
        };
        window.addEventListener(DRAG_EVENT, update);
        return () => window.removeEventListener(DRAG_EVENT, update);
    }, []);
    useEffect(() => {
        if (disabled) {setMenu(null); setDragTarget(null); setBrowserDragging(false);}
    }, [disabled]);
    const toggle = (path: string, open?: boolean) => {
        const next = new Set(closedRef.current);
        if (open ?? next.has(path)) next.delete(path); else next.add(path);
        updateClosed(next);
    };
    const focus = (path: string) => {
        const row = Array.from(root.current?.querySelectorAll<HTMLElement>('[data-path]') || []).find(element => element.dataset.path === path);
        if (!row) return;
        row.focus({preventScroll: true});
        row.scrollIntoView({block: 'nearest'});
        // Navigation follows selection for files in every tree: moving to the
        // next row opens its editor/preview without an additional Enter press.
        // Folders only receive focus; their expansion remains an explicit action.
        const node = inventory.byPath.get(path);
        if (node?.kind === 'file' && node.path !== selected) onSelect(node);
    };
    const openMenu = (event: MouseEvent<HTMLElement>, node: TreeNode | null) => {
        if (!onAction || disabled) return;
        event.preventDefault();
        event.stopPropagation();
        lastClick.current = null;
        setMenu({node, x: event.clientX, y: event.clientY, origin: event.currentTarget});
    };
    const navigate = (event: KeyboardEvent<HTMLElement>, row: Row, index: number) => {
        if (disabled || row.empty) return;
        lastClick.current = null;
        const position = available.indexOf(row);
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            focus(available[Math.max(0, Math.min(available.length - 1, position + (event.key === 'ArrowDown' ? 1 : -1)))].node.path);
        } else if (event.key === 'ArrowRight' && row.node.kind === 'folder') {
            event.preventDefault();
            if (closed.has(row.node.path)) toggle(row.node.path, true);
            else if (rows[index + 1] && !rows[index + 1].empty && rows[index + 1].depth > row.depth) focus(rows[index + 1].node.path);
        } else if (event.key === 'ArrowLeft') {
            event.preventDefault();
            if (row.node.kind === 'folder' && !closed.has(row.node.path)) toggle(row.node.path, false);
            else if (row.parent) focus(row.parent);
        } else if (event.key === 'Home' || event.key === 'End') {
            event.preventDefault();
            focus(available[event.key === 'Home' ? 0 : available.length - 1].node.path);
        } else if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            if (row.node.kind === 'folder') toggle(row.node.path); else onSelect(row.node);
        } else if (event.key === 'F2' && collection && onAction) {
            event.preventDefault();
            onAction('rename', row.node);
        } else if ((event.key === 'Delete' || event.key === 'Backspace' && event.metaKey) && collection && onAction) {
            event.preventDefault();
            onAction('delete', row.node);
        } else if ((event.key === 'ContextMenu' || event.key === 'F10' && event.shiftKey) && onAction) {
            event.preventDefault();
            const bounds = event.currentTarget.getBoundingClientRect();
            setMenu({node: row.node, x: bounds.left + 24, y: bounds.bottom, origin: event.currentTarget});
        }
    };
    const click = (event: MouseEvent<HTMLElement>, row: Row) => {
        if (disabled || row.empty) return;
        const labelClick = (event.target as Element).closest('.tree-label');
        const previous = lastClick.current;
        const deliberateDouble = !!labelClick && previous?.path === row.node.path && event.timeStamp - previous.time <= 250 && event.timeStamp > previous.time;
        lastClick.current = labelClick ? {path: row.node.path, time: event.timeStamp} : null;
        if (deliberateDouble && collection && onAction) {
            lastClick.current = null;
            onAction('rename', row.node);
            return;
        }
        if (row.node.kind === 'folder') toggle(row.node.path); else onSelect(row.node);
    };
    // Resolve every event independently: a rejected child/self drop must never
    // reuse the previously highlighted valid destination.
    const destinationAt = (element: EventTarget | null): string | null => {
        if (!(element instanceof Element) || !root.current?.contains(element)) return null;
        const row = element.closest<HTMLElement>('[data-path]');
        if (!row || !root.current.contains(row)) return '';
        if (row.dataset.kind === 'empty') return row.dataset.parent || '';
        return row.dataset.kind === 'folder' ? row.dataset.path! : row.dataset.parent || '';
    };
    const accepts = (transfer: DataTransfer, destination: string | null): 'move' | 'copy' | null => {
        if (disabled || destination === null || destination && inventory.byPath.get(destination)?.kind !== 'folder') return null;
        if (activeDrag) {
            if (!onMove || activeDrag.collection !== collection || !inventory.byPath.has(activeDrag.path)) return null;
            if (parentPath(activeDrag.path) === destination || isInside(destination, activeDrag.path)) return null;
            return 'move';
        }
        // A drag from another instance/library cannot become an import or root move.
        if (Array.from(transfer.types).includes(DRAG_TYPE)) return null;
        return onExternalDrop && Array.from(transfer.types).includes('Files') ? 'copy' : null;
    };
    const dragOver = (event: DragEvent<HTMLDivElement>) => {
        const destination = destinationAt(event.target);
        const action = accepts(event.dataTransfer, destination);
        setDragTarget(action ? destination : null);
        setBrowserDragging(!activeDrag && !!action);
        if (action) {event.preventDefault(); event.stopPropagation(); event.dataTransfer.dropEffect = action;}
        else event.dataTransfer.dropEffect = 'none';
    };
    const clearPointer = () => {
        const previous = gesture.current;
        gesture.current = null;
        cancelAnimationFrame(scrollFrame.current);
        if (previous?.dragging) {
            suppressClickUntil.current = performance.now() + 400;
            setActiveDrag(null);
            setPointerSource(null);
            setDragTarget(null);
        }
        if (previous && root.current?.hasPointerCapture(previous.pointerId)) root.current.releasePointerCapture(previous.pointerId);
    };
    const clearPointerRef = useRef(clearPointer);
    clearPointerRef.current = clearPointer;
    useEffect(() => {
        const escape = (event: globalThis.KeyboardEvent) => {
            if (event.key === 'Escape' && gesture.current?.dragging) {event.preventDefault(); clearPointerRef.current();}
        };
        const blur = () => clearPointerRef.current();
        window.addEventListener('keydown', escape, true);
        window.addEventListener('blur', blur);
        return () => {
            window.removeEventListener('keydown', escape, true);
            window.removeEventListener('blur', blur);
            cancelAnimationFrame(scrollFrame.current);
            if (gesture.current?.dragging) setActiveDrag(null);
        };
    }, []);
    useEffect(() => {if (disabled) clearPointerRef.current();}, [disabled]);
    const pointerDestination = (current: PointerGesture): string | null => {
        const target = destinationAt(document.elementFromPoint(current.x, current.y));
        if (target === null || isInside(target, current.node.path) || parentPath(current.node.path) === target) return null;
        return target;
    };
    const scrollWhileDragging = () => {
        const current = gesture.current;
        if (!current?.dragging) return;
        const container = root.current?.closest<HTMLElement>('.tree-scroll');
        if (container) {
            const bounds = container.getBoundingClientRect();
            if (current.x >= bounds.left && current.x <= bounds.right && current.y >= bounds.top && current.y <= bounds.bottom) {
                const distance = current.y < bounds.top + 28 ? current.y - bounds.top - 28 : current.y > bounds.bottom - 28 ? current.y - bounds.bottom + 28 : 0;
                if (distance) {
                    container.scrollTop += Math.sign(distance) * Math.max(2, Math.abs(distance) / 3);
                    setDragTarget(pointerDestination(current));
                }
            }
        }
        scrollFrame.current = requestAnimationFrame(scrollWhileDragging);
    };
    const pointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
        if (disabled || !onMove || !collection || event.button !== 0 || !event.isPrimary) return;
        const element = event.target instanceof Element ? event.target.closest<HTMLElement>('[data-path]') : null;
        if (!element || !root.current?.contains(element) || element.dataset.kind === 'empty') return;
        const node = inventory.byPath.get(element.dataset.path || '');
        if (!node) return;
        gesture.current = {pointerId: event.pointerId, node, startX: event.clientX, startY: event.clientY, x: event.clientX, y: event.clientY, dragging: false};
    };
    const pointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
        const current = gesture.current;
        if (!current || current.pointerId !== event.pointerId || !collection || disabled) return;
        if (event.pointerType === 'mouse' && !(event.buttons & 1)) {clearPointer(); return;}
        current.x = event.clientX;
        current.y = event.clientY;
        if (!current.dragging) {
            if (Math.hypot(current.x - current.startX, current.y - current.startY) < 6) return;
            current.dragging = true;
            root.current?.setPointerCapture(current.pointerId);
            setActiveDrag({collection, path: current.node.path});
            setPointerSource(current.node);
            scrollFrame.current = requestAnimationFrame(scrollWhileDragging);
        }
        event.preventDefault();
        if (ghost.current) ghost.current.style.transform = `translate(${current.x + 12}px, ${current.y + 12}px)`;
        setDragTarget(pointerDestination(current));
    };
    const pointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
        const current = gesture.current;
        if (!current || current.pointerId !== event.pointerId) return;
        current.x = event.clientX;
        current.y = event.clientY;
        const target = current.dragging && !disabled ? pointerDestination(current) : null;
        clearPointer();
        if (target !== null) onMove?.(current.node.path, target);
    };
    const drop = (event: DragEvent<HTMLDivElement>) => {
        const destination = destinationAt(event.target);
        const action = accepts(event.dataTransfer, destination);
        event.preventDefault();
        event.stopPropagation();
        setDragTarget(null);
        setBrowserDragging(false);
        if (action === 'move' && activeDrag && destination !== null) {
            const source = activeDrag.path;
            setActiveDrag(null);
            onMove?.(source, destination);
        } else if (action === 'copy' && destination !== null) onExternalDrop?.(event.dataTransfer, destination);
    };
    return <div ref={root} className={`guided-tree ${dragging ? 'is-dragging' : ''} ${target === '' ? 'root-drop-target' : ''}`} role="tree" aria-label={label} aria-disabled={disabled || undefined} data-library-root={collection}
        onContextMenu={event => openMenu(event, null)}
        onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerUp} onPointerCancel={clearPointer}
        onLostPointerCapture={() => {if (gesture.current?.dragging) clearPointer();}}
        onClickCapture={event => {if (performance.now() < suppressClickUntil.current) {event.preventDefault(); event.stopPropagation();}}}
        onDragLeave={event => {if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {setDragTarget(null); setBrowserDragging(false);}}}
        onDragOver={dragOver} onDrop={drop}>
        {rows.map((row, index) => {
            const isSource = !!drag && drag.collection === collection && isInside(row.node.path, drag.path);
            const highlighted = !row.empty && !isSource && target !== null && (row.node.path === target || (row.parent || '') === target);
            return <div key={row.node.path} data-path={row.node.path} data-kind={row.empty ? 'empty' : row.node.kind} data-parent={row.parent || ''} role={row.empty ? 'presentation' : 'treeitem'} aria-level={row.depth + 1}
                aria-expanded={row.node.kind === 'folder' ? !closed.has(row.node.path) || !!query : undefined}
                aria-selected={!row.empty && selected === row.node.path}
                tabIndex={row.empty || disabled ? undefined : selected === row.node.path || (!selectedVisible && index === 0) ? 0 : -1}
                className={`tree-row ${selected === row.node.path && !row.empty ? 'selected' : ''} ${row.empty ? 'empty-row' : ''} ${highlighted ? 'drop-target' : ''} ${isSource ? 'drag-source' : ''}`}
                style={{paddingLeft: 6 + row.depth * 20}}
                onClick={event => click(event, row)} onKeyDown={event => navigate(event, row, index)}
                onContextMenu={event => openMenu(event, row.empty ? inventory.byPath.get(row.parent || '') || null : row.node)}
                draggable={false}
                onDragStart={event => {
                    if (!onMove || !collection || disabled || row.empty) {event.preventDefault(); return;}
                    const source = {collection, path: row.node.path};
                    setActiveDrag(source);
                    event.dataTransfer.setData(DRAG_TYPE, JSON.stringify(source));
                    event.dataTransfer.effectAllowed = 'move';
                }}
                onDragEnd={() => setActiveDrag(null)}
                title={dragging || row.empty ? undefined : row.node.path}>
                <span className="tree-guides" aria-hidden="true">
                    {row.continuation.slice(1).map((continues, level) => continues ? <span className="tree-pipe" key={level} style={{left: 16 + level * 20}} /> : null)}
                    {row.depth > 0 && <><span className={`tree-pipe ${row.last ? 'last' : ''}`} style={{left: 16 + (row.depth - 1) * 20}} /><span className="tree-elbow" style={{left: 16 + (row.depth - 1) * 20}} /></>}
                </span>
                {row.empty ? <span className="empty-label">Empty folder</span> : <>
                    <span className={`tree-chevron ${row.node.kind === 'folder' && (!closed.has(row.node.path) || query) ? 'expanded' : ''}`}>
                        {row.node.kind === 'folder' && <Icon name="chevron" size={12} />}
                    </span>
                    <span className="tree-label"><Icon name={row.node.kind === 'folder' ? closed.has(row.node.path) && !query ? 'folder' : 'folder-open' : /\.(svg|png|jpg|jpeg|webp)$/i.test(row.node.name) ? 'image' : 'file'} /><span className="tree-name">{row.node.name}</span></span>
                    {row.node.kind === 'folder' && <span className="tree-count">{inventory.counts.get(row.node.path)}</span>}
                </>}
            </div>;
        })}
        {!rows.length && <div className="tree-no-results">{query ? 'No matching files' : 'No files yet'}</div>}
        {dragging && target !== null && <div className="drop-caption" role="status">{drag ? 'Move' : 'Import'} {target === '' ? 'to library root' : `into ${target}`}</div>}
        {pointerSource && createPortal(<div ref={ghost} className="tree-drag-ghost" aria-hidden="true" style={{transform: `translate(${(gesture.current?.x || 0) + 12}px, ${(gesture.current?.y || 0) + 12}px)`}}><Icon name={pointerSource.kind === 'folder' ? 'folder' : 'file'} /><span>{pointerSource.name}</span></div>, document.body)}
        {menu && onAction && !disabled && <ContextMenu menu={menu} collection={collection} onAction={onAction} onClose={restoreFocus => {setMenu(null); if (restoreFocus) menu.origin.focus();}} />}
    </div>;
});
