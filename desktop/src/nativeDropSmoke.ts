import {libraryDropTarget} from './fileImportTargets';

interface Check {name: string; passed: boolean; detail?: unknown;}

/** Geometry checks against real WKWebView layout; these do not synthesize an OS drag. */
export function runNativeDropSmoke(runtime: Record<string, unknown>): Check[] {
    const checks: Check[] = [];
    const add = (name: string, passed: boolean, detail?: unknown) => checks.push({name, passed, detail});
    const scale = runtime.native_drop_coordinates === 'logical' ? 1 : window.devicePixelRatio || 1;
    const at = (element: HTMLElement) => {
        element.scrollIntoView({block: 'nearest', inline: 'nearest'});
        const rect = element.getBoundingClientRect();
        return libraryDropTarget((rect.left + rect.width / 2) * scale, (rect.top + rect.height / 2) * scale, scale);
    };
    try {
        const tree = document.querySelector<HTMLElement>('[data-library-root="files"]');
        if (!tree) throw new Error('File template tree was not rendered.');
        const folder = tree.querySelector<HTMLElement>('[data-kind="folder"]');
        if (!folder) throw new Error('Sample folder was not rendered.');
        const folderTarget = at(folder.querySelector<HTMLElement>('.tree-label') || folder);
        add('Native drop geometry targets the folder beneath the cursor',
            folderTarget.collection === 'files' && folderTarget.targetFolder === folder.dataset.path, folderTarget);

        const file = tree.querySelector<HTMLElement>('[data-kind="file"]');
        if (!file) throw new Error('Sample file was not rendered.');
        const fileTarget = at(file.querySelector<HTMLElement>('.tree-label') || file);
        const path = file.dataset.path!;
        const parent = path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '';
        add('Native drop geometry targets a file’s parent instead of the file',
            fileTarget.collection === 'files' && fileTarget.targetFolder === parent, fileTarget);

        const scroll = tree.closest<HTMLElement>('.tree-scroll')!;
        scroll.scrollTop = scroll.scrollHeight;
        const rect = tree.getBoundingClientRect();
        const scrollRect = scroll.getBoundingClientRect();
        // The shared tree reserves eight CSS pixels after the last row.
        const rootTarget = libraryDropTarget((rect.left + 30) * scale, (Math.min(rect.bottom, scrollRect.bottom) - 3) * scale, scale);
        add('Native drop geometry recognizes blank library space as the root',
            rootTarget.collection === 'files' && rootTarget.targetFolder === '', rootTarget);

        const button = document.querySelector<HTMLElement>('button[aria-label="New file template"]');
        const editor = document.querySelector<HTMLElement>('[data-testid="yaml-editor"]');
        if (!button || !editor) throw new Error('Library control or editor was not rendered.');
        const buttonTarget = at(button);
        const editorTarget = at(editor);
        add('Native drops ignore action buttons and editor content',
            buttonTarget.collection === null && editorTarget.collection === null, {buttonTarget, editorTarget});
        add('macOS host identifies AppKit logical drop coordinates', runtime.native_drop_coordinates === 'logical', {
            coordinateUnits: runtime.native_drop_coordinates, devicePixelRatio: window.devicePixelRatio,
        });
        scroll.scrollTop = 0;
    } catch (error) {
        add('Native drop geometry suite completed', false, String(error));
    }
    return checks;
}
