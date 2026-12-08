import type {BinaryAsset} from './types';
import type {ImportEntry} from './serviceTypes';

// Leave room in the 16 MB transaction envelope for the current recovery draft.
const MAX_IMPORT_BYTES = 8 * 1024 * 1024;
const MAX_IMPORT_ENTRIES = 4096;

interface ImportBudget {bytes: number; entries: number;}
type Uploader = (file: File) => Promise<BinaryAsset>;

function countEntry(budget: ImportBudget): void {
    if (++budget.entries > MAX_IMPORT_ENTRIES) throw new Error('Import up to 4,096 files and folders at a time.');
}

async function fileEntry(file: File, path: string, budget: ImportBudget, upload?: Uploader): Promise<ImportEntry> {
    countEntry(budget);
    if (upload) return {path, kind: 'file', asset: await upload(file)};
    budget.bytes += file.size;
    if (budget.bytes > MAX_IMPORT_BYTES) throw new Error('Import up to 8 MB of files at a time in the browser preview.');
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = '';
    for (let offset = 0; offset < bytes.length; offset += 8192) {
        binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
    }
    return {path, kind: 'file', data: btoa(binary)};
}

/** Folder pickers supply relative paths, but browsers do not enumerate empty folders. */
export async function readSelectedFiles(files: FileList | readonly File[], upload?: Uploader): Promise<ImportEntry[]> {
    const selected = Array.from(files);
    const result: ImportEntry[] = [];
    const budget = {bytes: 0, entries: 0};
    for (const file of selected) result.push(await fileEntry(file, file.webkitRelativePath || file.name, budget, upload));
    return result;
}

/** Read every directory-reader batch: Chromium returns at most 100 per batch. */
async function readDirectory(entry: FileSystemDirectoryEntry): Promise<FileSystemEntry[]> {
    const reader = entry.createReader();
    const result: FileSystemEntry[] = [];
    for (;;) {
        const batch = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject));
        if (!batch.length) return result;
        result.push(...batch);
        if (result.length > MAX_IMPORT_ENTRIES) throw new Error('Import up to 4,096 files and folders at a time.');
    }
}

export async function readDroppedEntries(transfer: DataTransfer, upload?: Uploader): Promise<ImportEntry[]> {
    // Capture handles synchronously. The browser protects DataTransfer after
    // the drop event returns, even while an asynchronous directory read runs.
    const dropped = Array.from(transfer.items || []).filter(item => item.kind === 'file').map(item => ({
        entry: item.webkitGetAsEntry?.() || null,
        file: item.getAsFile(),
    }));
    const fallbackFiles = Array.from(transfer.files || []);
    if (!dropped.length) return readSelectedFiles(fallbackFiles, upload);
    const result: ImportEntry[] = [];
    const budget = {bytes: 0, entries: 0};
    const visit = async (entry: FileSystemEntry, prefix: string): Promise<void> => {
        const path = prefix ? `${prefix}/${entry.name}` : entry.name;
        if (entry.isDirectory) {
            countEntry(budget);
            result.push({path, kind: 'folder'});
            for (const child of await readDirectory(entry as FileSystemDirectoryEntry)) await visit(child, path);
        } else if (entry.isFile) {
            const file = await new Promise<File>((resolve, reject) => (entry as FileSystemFileEntry).file(resolve, reject));
            result.push(await fileEntry(file, path, budget, upload));
        } else {
            throw new Error(`“${path}” is not a regular file or folder.`);
        }
    };
    for (const item of dropped) {
        if (item.entry) await visit(item.entry, '');
        else if (item.file) result.push(await fileEntry(item.file, item.file.name, budget, upload));
        else throw new Error('The browser could not read one of the dropped items. Try the import button instead.');
    }
    return result;
}
