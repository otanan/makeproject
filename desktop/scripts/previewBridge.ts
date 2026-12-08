import {spawn, type ChildProcessWithoutNullStreams} from 'node:child_process';
import {existsSync, readFileSync, realpathSync} from 'node:fs';
import {homedir, tmpdir} from 'node:os';
import type {IncomingMessage, ServerResponse} from 'node:http';
import {basename, dirname, join, resolve, sep} from 'node:path';
import {StringDecoder} from 'node:string_decoder';
import type {Plugin, PreviewServer, ViteDevServer} from 'vite';
import type {PreviewRequest, PreviewResult} from '../src/types';
import type {ServiceResponse} from '../src/serviceTypes';

const MAX_REQUEST_BYTES = 16 * 1024 * 1024;
const MAX_RESPONSE_CHARACTERS = 32 * 1024 * 1024;
const PREVIEW_TIMEOUT_MS = 2000;
const previewPort = Number(process.env.MAKEPROJECT_PREVIEW_PORT || 1420);
if (!Number.isInteger(previewPort) || previewPort < 1024 || previewPort > 65535) throw new Error('Invalid preview port.');
const ALLOWED_ORIGINS = new Set([`http://127.0.0.1:${previewPort}`, `http://localhost:${previewPort}`]);

function libraryDataRoot(): string {
    return process.env.MAKEPROJECT_LIBRARY_DIR || process.env.MAKEPROJECT_LAB_DATA_DIR
        || join(homedir(), 'Library', 'Application Support', 'MakeProject Browser');
}

function canonicalPath(path: string): string {
    let current = resolve(path);
    const missing: string[] = [];
    while (!existsSync(current) && dirname(current) !== current) {
        missing.unshift(basename(current));
        current = dirname(current);
    }
    return join(realpathSync(current), ...missing);
}

function isolatedTests(): boolean {
    if (process.env.MAKEPROJECT_LAB_TEST_MODE !== '1' || !process.env.MAKEPROJECT_LAB_DATA_DIR) return false;
    try {
        const root = canonicalPath(libraryDataRoot());
        return [tmpdir(), '/private/tmp'].some(path => {
            const temp = canonicalPath(path);
            return root.startsWith(temp + sep);
        });
    } catch { return false; }
}

interface PendingPreview {
    request: PreviewRequest;
    started: number;
    resolve: (result: PreviewResult) => void;
    timer: ReturnType<typeof setTimeout>;
}

interface Worker {
    process: ChildProcessWithoutNullStreams;
    decoder: StringDecoder;
    output: string;
}

/** A pipe-only Python supervisor. Python never opens a listening socket. */
export class PreviewSupervisor {
    private worker: Worker | undefined;
    private pending: PendingPreview | undefined;

    constructor(private readonly root: string) {}

    private failure(pending: PendingPreview, message: string): PreviewResult {
        return {
            revision: pending.request.revision,
            tree: [],
            elapsed_ms: performance.now() - pending.started,
            error: {message},
        };
    }

    private stopWorker(): void {
        const worker = this.worker;
        this.worker = undefined;
        if (!worker) return;
        try {
            if (process.platform !== 'win32' && worker.process.pid) {
                // detached:true places the interpreter and its children in a
                // private process group, matching the native Tauri supervisor.
                process.kill(-worker.process.pid, 'SIGKILL');
            } else {
                worker.process.kill('SIGKILL');
            }
        } catch {
            worker.process.kill('SIGKILL');
        }
        worker.process.stdin.destroy();
        worker.process.stdout.destroy();
        worker.process.stderr.destroy();
    }

    cancel(message = 'Preview superseded by a newer edit.'): void {
        const pending = this.pending;
        this.pending = undefined;
        if (pending) {
            clearTimeout(pending.timer);
            this.stopWorker();
            pending.resolve(this.failure(pending, message));
        }
    }

    stop(): void {
        this.cancel('Preview stopped.');
        this.stopWorker();
    }

    private launch(): Worker {
        const override = process.env.MAKEPROJECT_PROTOTYPE_WORKER;
        const executable = process.platform === 'win32'
            ? 'makeproject-prototype-worker.exe' : 'makeproject-prototype-worker';
        const packaged = join(this.root, 'src-tauri', 'resources', 'worker', executable);
        let command: string;
        let args: string[];
        if (override || (process.env.MAKEPROJECT_PROTOTYPE_SOURCE !== '1' && existsSync(packaged))) {
            command = override || packaged;
            args = [];
        } else {
            command = process.env.MAKEPROJECT_PROTOTYPE_PYTHON || 'python3';
            args = ['-u', join(this.root, 'backend', 'worker.py')];
        }
        const child = spawn(command, args, {
            stdio: 'pipe',
            detached: process.platform !== 'win32',
            env: {...process.env, PYTHONUNBUFFERED: '1', MAKEPROJECT_LAB_DATA_DIR: libraryDataRoot()},
        });
        const worker: Worker = {process: child, decoder: new StringDecoder('utf8'), output: ''};
        this.worker = worker;
        child.stdout.on('data', (chunk: Buffer) => {
            if (this.worker !== worker) return;
            worker.output += worker.decoder.write(chunk);
            if (worker.output.length > MAX_RESPONSE_CHARACTERS) {
                this.cancel('Preview output exceeds the prototype limit.');
                return;
            }
            let newline = worker.output.indexOf('\n');
            while (newline !== -1) {
                const line = worker.output.slice(0, newline);
                worker.output = worker.output.slice(newline + 1);
                const pending = this.pending;
                if (pending) {
                    try {
                        const result = JSON.parse(line) as PreviewResult;
                        if (result.revision !== pending.request.revision || !Array.isArray(result.tree)) {
                            throw new Error('Unexpected Python response.');
                        }
                        this.pending = undefined;
                        clearTimeout(pending.timer);
                        pending.resolve(result);
                    } catch {
                        this.cancel('Invalid Python response. The next edit will restart the worker.');
                    }
                }
                newline = worker.output.indexOf('\n');
            }
        });
        // Consume stderr so an interpreter diagnostic cannot block its pipe.
        child.stderr.on('data', () => {});
        child.on('error', (error) => {
            if (this.worker === worker) {
                this.cancel(`Could not start the preview worker: ${error.message}`);
                this.stopWorker();
            }
        });
        child.on('exit', () => {
            if (this.worker === worker) {
                this.cancel('The Python worker exited. The next edit will restart it.');
                this.stopWorker();
            }
        });
        child.stdin.on('error', () => {
            if (this.worker === worker) this.cancel('The Python worker stopped. Edit to restart it.');
        });
        return worker;
    }

    preview(request: PreviewRequest): Promise<PreviewResult> {
        this.cancel();
        return new Promise((resolve) => {
            const started = performance.now();
            const timer = setTimeout(() => {
                this.cancel('Python preview exceeded 2 seconds and was stopped. Edit the snippet to try again.');
            }, PREVIEW_TIMEOUT_MS);
            this.pending = {request, started, resolve, timer};
            try {
                const worker = this.worker || this.launch();
                worker.process.stdin.write(`${JSON.stringify(request)}\n`);
            } catch (error) {
                this.cancel(`Could not run the preview: ${String(error)}`);
            }
        });
    }
}

interface PendingService {
    resolve: (response: ServiceResponse) => void;
    reject: (error: Error) => void;
}

/** Serial durable operations: preview cancellation never touches this process. */
export class LibrarySupervisor {
    private worker: Worker | undefined;
    private pending: PendingService | undefined;
    private queue: Promise<void> = Promise.resolve();
    private closing = false;

    constructor(private readonly root: string) {}

    private fail(error: Error): void {
        const pending = this.pending;
        this.pending = undefined;
        pending?.reject(error);
    }

    private launch(): Worker {
        const override = process.env.MAKEPROJECT_PROTOTYPE_WORKER;
        const executable = process.platform === 'win32'
            ? 'makeproject-prototype-worker.exe' : 'makeproject-prototype-worker';
        const packaged = join(this.root, 'src-tauri', 'resources', 'worker', executable);
        const usePackage = override || (process.env.MAKEPROJECT_PROTOTYPE_SOURCE !== '1' && existsSync(packaged));
        const command = usePackage ? (override || packaged) : (process.env.MAKEPROJECT_PROTOTYPE_PYTHON || 'python3');
        const args = usePackage ? ['--service'] : ['-u', join(this.root, 'backend', 'worker.py'), '--service'];
        const dataRoot = libraryDataRoot();
        const child = spawn(command, args, {
            stdio: 'pipe',
            // Control+C in the browser launcher must not interrupt a disk write.
            // Closing the parent pipe instead lets the current operation finish.
            detached: process.platform !== 'win32',
            env: {...process.env, PYTHONUNBUFFERED: '1', MAKEPROJECT_LAB_DATA_DIR: dataRoot},
        });
        const worker: Worker = {process: child, decoder: new StringDecoder('utf8'), output: ''};
        this.worker = worker;
        child.stdout.on('data', (chunk: Buffer) => {
            if (this.worker !== worker) return;
            worker.output += worker.decoder.write(chunk);
            if (worker.output.length > MAX_RESPONSE_CHARACTERS) {
                this.fail(new Error('Library response exceeds the supported limit. Reload the library before retrying.'));
                // EOF is cooperative; do not kill a potentially committed write.
                child.stdin.end();
                return;
            }
            let newline = worker.output.indexOf('\n');
            while (newline !== -1) {
                const line = worker.output.slice(0, newline);
                worker.output = worker.output.slice(newline + 1);
                const pending = this.pending;
                this.pending = undefined;
                if (pending) {
                    try {
                        const response = JSON.parse(line) as ServiceResponse;
                        if (typeof response?.ok !== 'boolean') throw new Error('Invalid service response');
                        pending.resolve(response);
                    } catch {
                        pending.reject(new Error('Invalid library response. Reload the library before retrying.'));
                        child.stdin.end();
                    }
                }
                newline = worker.output.indexOf('\n');
            }
        });
        child.stderr.on('data', () => {});
        child.on('error', error => {
            if (this.worker !== worker) return;
            this.worker = undefined;
            this.fail(new Error(`Could not start the library service: ${error.message}`));
        });
        child.on('exit', () => {
            if (this.worker !== worker) return;
            this.worker = undefined;
            this.fail(new Error('The library service stopped. Reload the library before retrying a save.'));
        });
        child.stdin.on('error', () => {
            if (this.worker === worker) this.fail(new Error('The library connection closed. Reload before retrying a save.'));
        });
        return worker;
    }

    request(request: Record<string, unknown>): Promise<ServiceResponse> {
        const operation = this.queue.then(() => {
            if (this.closing) throw new Error('The library service is closing.');
            const payload = `${JSON.stringify(request)}\n`;
            if (Buffer.byteLength(payload) > MAX_REQUEST_BYTES) throw new RangeError('Library request exceeds the 16 MB limit.');
            return new Promise<ServiceResponse>((resolve, reject) => {
                this.pending = {resolve, reject};
                try {
                    const worker = this.worker || this.launch();
                    worker.process.stdin.write(payload);
                } catch (error) {
                    this.fail(error instanceof Error ? error : new Error(String(error)));
                }
            });
        });
        this.queue = operation.then(() => {}, () => {});
        return operation;
    }

    stop(): void {
        this.closing = true;
        // All bytes for the active request precede EOF. Python finishes it, then
        // exits. No signal or timeout can interrupt its write/refactor transaction.
        this.worker?.process.stdin.end();
    }
}

function reply(response: ServerResponse, status: number, value: unknown): void {
    if (response.destroyed || response.writableEnded) return;
    const body = JSON.stringify(value);
    response.writeHead(status, {
        'Content-Type': 'application/json; charset=utf-8',
        'Content-Length': Buffer.byteLength(body),
        'Cache-Control': 'no-store',
    });
    response.end(body);
}

function allowed(request: IncomingMessage): boolean {
    const host = request.headers.host?.split(':')[0];
    const origin = request.headers.origin;
    return (host === '127.0.0.1' || host === 'localhost')
        && (origin === undefined || ALLOWED_ORIGINS.has(origin));
}

async function readJSON(request: IncomingMessage): Promise<unknown> {
    let size = 0;
    const chunks: Buffer[] = [];
    for await (const chunk of request) {
        const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
        size += buffer.length;
        if (size > MAX_REQUEST_BYTES) throw new RangeError('Preview snapshot exceeds the 16 MB prototype limit.');
        chunks.push(buffer);
    }
    return JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}');
}

export function validateBrowserLibraryRequest(request: Record<string, unknown>): void {
    if (request.version !== 1 || typeof request.action !== 'string') throw new Error('Invalid library protocol request.');
    const operation = request.operation as {kind?: unknown} | undefined;
    if (request.action === 'manage' && operation?.kind === 'import_paths') {
        throw new Error('Importing local paths is only available in the desktop app. Choose or drop files in the browser instead.');
    }
}

function installBridge(server: ViteDevServer | PreviewServer): void {
    const version = JSON.parse(readFileSync(join(server.config.root, 'package.json'), 'utf8')).version as string;
    for (const port of [server.config.server.port, server.config.preview.port]) {
        if (port) {
            ALLOWED_ORIGINS.add(`http://127.0.0.1:${port}`);
            ALLOWED_ORIGINS.add(`http://localhost:${port}`);
        }
    }
    const supervisor = new PreviewSupervisor(server.config.root);
    const library = new LibrarySupervisor(server.config.root);
    const stop = () => {supervisor.stop(); library.stop();};
    process.once('exit', stop);
    // Vite's CLI can re-send SIGINT with its default disposition, bypassing
    // Node's exit event. Run first so detached Python processes cannot survive
    // Control+C; leave Vite's own listeners responsible for terminating Vite.
    process.prependOnceListener('SIGINT', stop);
    process.prependOnceListener('SIGTERM', stop);
    server.httpServer?.once('close', () => {
        stop();
        process.removeListener('exit', stop);
        process.removeListener('SIGINT', stop);
        process.removeListener('SIGTERM', stop);
    });
    server.middlewares.use(async (request, response, next) => {
        const path = request.url?.split('?')[0];
        if (!path?.startsWith('/api/')) {
            next();
            return;
        }
        if (!allowed(request)) {
            reply(response, 403, {error: 'Local prototype requests only.'});
            return;
        }
        if (request.method === 'GET' && (path === '/api/health' || path === '/api/runtime')) {
            reply(response, 200, {
                host: 'Browser preview', engine: 'MakeProject Python worker over local pipes',
                version,
                python_timeout_ms: PREVIEW_TIMEOUT_MS,
                library_data_dir: libraryDataRoot(),
                isolated_tests: isolatedTests(),
            });
            return;
        }
        if (request.method !== 'POST' || (path !== '/api/preview' && path !== '/api/cancel' && path !== '/api/library')) {
            reply(response, 404, {error: 'Unknown endpoint.'});
            return;
        }
        if (request.headers['content-type']?.split(';')[0] !== 'application/json') {
            reply(response, 415, {error: 'JSON requests only.'});
            return;
        }
        try {
            const body = await readJSON(request);
            if (!body || typeof body !== 'object' || Array.isArray(body)) {
                throw new Error('Request must be a JSON object.');
            }
            if (path === '/api/cancel') {
                supervisor.cancel();
                reply(response, 200, {cancelled: true});
                return;
            }
            if (path === '/api/library') {
                const request = body as Record<string, unknown>;
                validateBrowserLibraryRequest(request);
                reply(response, 200, await library.request(request));
                return;
            }
            const snapshot = body as PreviewRequest;
            if (!Number.isSafeInteger(snapshot.revision) || typeof snapshot.yaml !== 'string') {
                throw new Error('Preview requires a numeric revision and text YAML.');
            }
            reply(response, 200, await supervisor.preview(snapshot));
        } catch (error) {
            reply(response, error instanceof RangeError ? 413 : 400, {error: String(error)});
        }
    });
}

export function previewBridge(): Plugin {
    return {
        name: 'makeproject-prototype-python-pipes',
        configureServer: installBridge,
        configurePreviewServer: installBridge,
    };
}
