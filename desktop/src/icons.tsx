import type {CSSProperties} from 'react';

export function Icon({name, size = 16, style}: {name: string; size?: number; style?: CSSProperties}) {
    const paths: Record<string, React.ReactNode> = {
        folder: <path d="M3 6h6l2 2h10v12H3z" />,
        'folder-open': <><path d="M3 17V6h6l2 2h9v3" /><path d="M3 20h16l3-9H6z" /></>,
        file: <><path d="M5 3h9l5 5v13H5z" /><path d="M14 3v6h5" /></>,
        image: <><rect x="3" y="3" width="18" height="18" rx="2" /><circle cx="8" cy="8" r="1.3" /><path d="m3 17 6-6 4 4 3-3 5 5" /></>,
        chevron: <path d="m9 6 6 6-6 6" />,
        search: <><circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 4 4" /></>,
        settings: <><path d="M4 7h16M4 17h16" /><circle cx="9" cy="7" r="3" fill="var(--chrome)" /><circle cx="15" cy="17" r="3" fill="var(--chrome)" /></>,
        help: <><circle cx="12" cy="12" r="9" /><path d="M9.5 9a2.5 2.5 0 1 1 4 2c-1 .6-1.5 1-1.5 2" /><path d="M12 16h.01" /></>,
        copy: <><rect x="8" y="8" width="13" height="13" rx="2" /><path d="M16 8V3H3v13h5" /></>,
        close: <path d="m6 6 12 12M18 6 6 18" />,
        plus: <path d="M12 5v14M5 12h14" />,
        check: <path d="m5 12 4 4L19 6" />,
        arrow: <path d="M5 12h14m-5-5 5 5-5 5" />,
        'arrow-up-right': <path d="M7 17 17 7M7 7h10v10" />,
        undo: <><path d="M9 5 3 11l6 6M3 11h10a7 7 0 0 1 7 7" /></>,
        redo: <><path d="m15 5 6 6-6 6M21 11H11a7 7 0 0 0-7 7" /></>,
        refresh: <><path d="M20 11a8 8 0 1 0-2 7M20 4v7h-7" /></>,
        sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" /></>,
        moon: <path d="M20 14A9 9 0 0 1 10 3a9 9 0 1 0 10 11Z" />,
        monitor: <><rect x="3" y="4" width="18" height="13" rx="2" /><path d="M8 21h8m-4-4v4" /></>,
    };
    return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={style}>{paths[name] || paths.file}</svg>;
}
