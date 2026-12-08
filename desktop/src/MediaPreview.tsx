import {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import type {PointerEvent as ReactPointerEvent} from 'react';
import {libraryRequest} from './bridge';
import {Icon} from './icons';
import type {BinaryValue} from './types';
import './mediaPreview.css';

export interface MediaPreviewProps {
    path: string;
    dataUrl?: string;
    asset?: BinaryValue;
    expectedLocation?: string;
}

interface RenderedMedia {
    kind: 'pdf' | 'image';
    dataUrl: string;
    width: number;
    height: number;
    page: number;
    pageCount: number;
}

const extensions = /\.(pdf|svg|svgz|png|jpe?g|gif|webp|bmp|tiff?|ico|icns|heic|heif|avif)$/i;
const needsDecoder = /\.(pdf|svgz|tiff?|icns|heic|heif)$/i;
const clamp = (value: number, minimum: number, maximum: number) => Math.max(minimum, Math.min(maximum, value));

/** One shared, read-only viewer for library assets and generated-file previews. */
export function MediaPreview({path, dataUrl, asset, expectedLocation}: MediaPreviewProps) {
    const assetIdentity = typeof asset === 'string' ? asset : asset?.assetId;
    const source = useMemo(() => ({path, dataUrl, asset, expectedLocation}), [path, dataUrl, assetIdentity, expectedLocation]);
    const [position, setPosition] = useState({source, page: 1});
    const page = position.source === source ? position.page : 1;
    const [pageText, setPageText] = useState('1');
    const [retry, setRetry] = useState(0);
    const [response, setResponse] = useState<{source: typeof source; page: number; media: RenderedMedia} | null>(null);
    const [failure, setFailure] = useState<{source: typeof source; message: string} | null>(null);
    const [pending, setPending] = useState(false);
    const [view, setView] = useState({source, fit: true, zoom: 1});
    const [size, setSize] = useState({width: 0, height: 0});
    const [dragging, setDragging] = useState(false);
    const viewport = useRef<HTMLDivElement>(null);
    const pan = useRef<{id: number; x: number; y: number; left: number; top: number} | null>(null);
    const center = useRef<{x: number; y: number} | null>(null);
    const media = response?.source === source ? response.media : null;
    const error = failure?.source === source ? failure.message : '';
    const supported = extensions.test(path) || !!dataUrl?.startsWith('data:image/') || !!dataUrl?.startsWith('data:application/pdf');
    const fitting = view.source !== source || view.fit;
    const width = media?.width || 0;
    const height = media?.height || 0;
    const maxZoom = width && height ? Math.min(8, 16384 / Math.max(width, height)) : 8;
    const minZoom = Math.min(0.05, maxZoom);
    const fitZoom = width && height ? Math.min(maxZoom, Math.max(1, size.width - 24) / width, Math.max(1, size.height - 24) / height) : 1;
    const zoom = fitting ? fitZoom : clamp(view.zoom, minZoom, maxZoom);
    const canPan = width * zoom > size.width || height * zoom > size.height;
    const ready = !!media && width > 0 && height > 0 && !error;

    useEffect(() => {setPageText(String(page));}, [source, page]);
    useEffect(() => {
        let cancelled = false;
        setFailure(null);
        if (!supported) {setPending(false); return;}
        setPending(true);
        const load = async () => {
            let result: RenderedMedia;
            if (source.asset !== undefined || needsDecoder.test(path) || dataUrl?.startsWith('data:application/pdf')) {
                let input = source.asset;
                if (input === undefined) {
                    const match = dataUrl?.match(/^data:[^,]*;base64,([\s\S]*)$/);
                    if (!match) throw new Error('This preview has no readable source data.');
                    input = match[1];
                }
                result = await libraryRequest<RenderedMedia>({action: 'media_preview', asset: input, name: path, page, maxEdge: 1600, expectedLocation});
                if (!result.dataUrl?.startsWith('data:image/') || !Number.isFinite(result.width) || !Number.isFinite(result.height) || result.width <= 0 || result.height <= 0 || !Number.isInteger(result.pageCount) || result.pageCount < 1) {
                    throw new Error('The local decoder returned an invalid preview.');
                }
            } else {
                if (!dataUrl?.startsWith('data:image/')) throw new Error('A visual preview is not available for this file type.');
                result = {kind: 'image', dataUrl, width: 0, height: 0, page: 1, pageCount: 1};
            }
            if (!cancelled) setResponse({source, page, media: result});
        };
        void load().catch(error => {
            if (!cancelled) {setFailure({source, message: String(error instanceof Error ? error.message : error)}); setPending(false);}
        });
        return () => {cancelled = true;};
    }, [source, page, retry, supported]);

    useLayoutEffect(() => {
        const element = viewport.current;
        if (!element) return;
        const update = () => setSize({width: element.clientWidth, height: element.clientHeight});
        update();
        const observer = new ResizeObserver(update);
        observer.observe(element);
        return () => observer.disconnect();
    }, []);
    useLayoutEffect(() => {
        const element = viewport.current;
        if (!element) return;
        if (fitting) {element.scrollLeft = 0; element.scrollTop = 0; center.current = null;}
        else if (center.current) {
            element.scrollLeft = center.current.x * zoom + Math.max(12, (element.clientWidth - width * zoom) / 2) - element.clientWidth / 2;
            element.scrollTop = center.current.y * zoom + Math.max(12, (element.clientHeight - height * zoom) / 2) - element.clientHeight / 2;
            center.current = null;
        }
    }, [source, page, zoom, fitting]);
    useEffect(() => {
        pan.current = null;
        setDragging(false);
    }, [source, page]);

    const zoomBy = (factor: number) => {
        if (!ready) return;
        const element = viewport.current;
        if (element) center.current = {
            x: (element.scrollLeft + element.clientWidth / 2 - Math.max(12, (element.clientWidth - width * zoom) / 2)) / zoom,
            y: (element.scrollTop + element.clientHeight / 2 - Math.max(12, (element.clientHeight - height * zoom) / 2)) / zoom,
        };
        setView({source, fit: false, zoom: clamp(zoom * factor, minZoom, maxZoom)});
    };
    const fit = () => {center.current = null; setView({source, fit: true, zoom: 1});};
    const changePage = (value: number) => {
        if (!media || pending || !Number.isFinite(value)) {setPageText(String(page)); return;}
        const next = clamp(Math.round(value), 1, media.pageCount);
        setPageText(String(next));
        if (next === page) return;
        setPending(true);
        setPosition({source, page: next});
        fit();
    };
    const beginPan = (event: ReactPointerEvent<HTMLDivElement>) => {
        if (!canPan || event.button !== 0 || !event.isPrimary) return;
        const element = event.currentTarget;
        pan.current = {id: event.pointerId, x: event.clientX, y: event.clientY, left: element.scrollLeft, top: element.scrollTop};
        element.setPointerCapture(event.pointerId);
        setDragging(true);
        event.preventDefault();
    };
    const endPan = (event: ReactPointerEvent<HTMLDivElement>) => {
        if (pan.current?.id !== event.pointerId) return;
        pan.current = null;
        setDragging(false);
        if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    };

    return <section className="media-preview-widget" aria-label={`Preview ${path}`} data-testid="media-preview">
        {supported && <div className="media-toolbar" role="toolbar" aria-label="Preview controls">
            {media?.kind === 'pdf' && <div className="media-page-controls">
                <button type="button" className="icon-button" aria-label="Previous page" title="Previous page" disabled={pending || page <= 1} onClick={() => changePage(page - 1)}>‹</button>
                <input type="number" min={1} max={media.pageCount} step={1} aria-label="PDF page" value={pageText} disabled={pending}
                    onChange={event => setPageText(event.target.value)} onBlur={() => changePage(Number(pageText))}
                    onKeyDown={event => {if (event.key === 'Enter') {event.preventDefault(); changePage(Number(pageText));} else if (event.key === 'Escape') setPageText(String(page));}} />
                <span className="media-page-count">of {media.pageCount}</span>
                <button type="button" className="icon-button" aria-label="Next page" title="Next page" disabled={pending || page >= media.pageCount} onClick={() => changePage(page + 1)}>›</button>
            </div>}
            <div className="media-zoom-controls">
                <button type="button" className="icon-button" aria-label="Zoom out" title="Zoom out" disabled={!ready || zoom <= minZoom} onClick={() => zoomBy(1 / 1.25)}>−</button>
                <output aria-label="Preview zoom">{ready ? `${Math.round(zoom * 100)}%` : '—'}</output>
                <button type="button" className="icon-button" aria-label="Zoom in" title="Zoom in" disabled={!ready || zoom >= maxZoom} onClick={() => zoomBy(1.25)}>+</button>
                <button type="button" className="text-button media-fit" aria-label="Fit preview to pane" aria-pressed={fitting} disabled={!ready} onClick={fit}>Fit</button>
            </div>
        </div>}
        <div ref={viewport} className={`media-viewport ${canPan ? 'can-pan' : ''} ${dragging ? 'is-panning' : ''}`} tabIndex={ready ? 0 : undefined}
            aria-label="File preview canvas" data-testid="media-viewport" onPointerDown={beginPan} onPointerUp={endPan} onPointerCancel={endPan}
            onLostPointerCapture={() => {pan.current = null; setDragging(false);}}
            onPointerMove={event => {const current = pan.current; if (current?.id === event.pointerId) {event.currentTarget.scrollLeft = current.left + current.x - event.clientX; event.currentTarget.scrollTop = current.top + current.y - event.clientY;}}}
            onKeyDown={event => {if (event.key === '+' || event.key === '=') {event.preventDefault(); zoomBy(1.25);} else if (event.key === '-') {event.preventDefault(); zoomBy(1 / 1.25);} else if (event.key.toLowerCase() === 'f') {event.preventDefault(); fit();}}}>
            {!supported ? <div className="media-message"><Icon name="file" size={28} /><p>A visual preview is not available for this file type.</p><p>The original file is copied unchanged when you generate a project.</p></div>
                : error ? <div className="media-message" role="alert"><Icon name="file" size={28} /><p>{error}</p><button type="button" className="text-button" onClick={() => setRetry(value => value + 1)}>Retry preview</button></div>
                : <div className="media-stage" style={{minWidth: ready ? Math.max(size.width, width * zoom + 24) : '100%', minHeight: ready ? Math.max(size.height, height * zoom + 24) : '100%'}}>
                    {media && <img key={`${path}:${response?.page}:${retry}`} className={`media-image ${media.kind === 'pdf' ? 'is-paper' : ''}`} data-testid="media-image"
                        src={media.dataUrl} alt={path} draggable={false} style={{width: ready ? width * zoom : undefined, height: ready ? height * zoom : undefined, visibility: width && height ? 'visible' : 'hidden', opacity: pending && response?.page !== page ? 0.5 : 1}}
                        onLoad={event => {
                            if (response?.source !== source || response.page !== page) return;
                            const image = event.currentTarget;
                            if (!image.naturalWidth || !image.naturalHeight) {setFailure({source, message: 'This image has no visible dimensions.'}); setPending(false); return;}
                            if (!media.width || !media.height) setResponse({source, page, media: {...media, width: image.naturalWidth, height: image.naturalHeight}});
                            setPending(false);
                        }}
                        onError={() => {setFailure({source, message: 'This image could not be displayed. The file may be damaged or unsupported.'}); setPending(false);}} />}
                </div>}
        </div>
        {supported && pending && !error && <div className="media-loading" role="status">Loading preview…</div>}
    </section>;
}
