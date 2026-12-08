import './polyfills';
import React from 'react';
import {markStartup, reportStartup} from './startupProfile';
import {revealStartupWindow} from './startupWindow';
import {closeApp, onCloseRequested} from './bridge';
import {createRoot} from 'react-dom/client';
import App from './App';
import {enableDiagnostics} from './diagnostics';
import './styles.css';
import {invoke, isTauri} from '@tauri-apps/api/core';

markStartup('entry-evaluated');

async function start() {
    const root = createRoot(document.getElementById('root')!);
    if (typeof WeakRef !== 'function') {
        root.render(<StartupFailure needsUpdate />);
        return;
    }
    // Render and start loading the library while optional diagnostics initialize.
    const runtimeRequest = isTauri() ? invoke<Record<string, unknown>>('runtime_info') : Promise.resolve(null);
    root.render(<StartupBoundary><App /></StartupBoundary>);
    const runtime = await runtimeRequest;
    markStartup('runtime-ready');
    if (runtime?.native_test || runtime?.benchmark || runtime?.startup_profile) enableDiagnostics();
    if (runtime?.startup_profile) void reportStartup(runtime);
    if (runtime?.benchmark && runtime.benchmark_state) {
        const {workloads: _workloads, ...state} = runtime.benchmark_state as Record<string, unknown>;
        type Lab = {getLibraryReady(): boolean; restoreState(state: unknown): void};
        const host = window as unknown as {__MAKEPROJECT_LAB__?: Lab};
        for (let attempt = 0; attempt < 400 && !host.__MAKEPROJECT_LAB__?.getLibraryReady(); attempt++) {
            await new Promise(resolve => setTimeout(resolve, 25));
        }
        if (!host.__MAKEPROJECT_LAB__?.getLibraryReady()) throw new Error('Benchmark library did not initialize.');
        host.__MAKEPROJECT_LAB__.restoreState(state);
    }
    if (runtime) {
        if (runtime.native_test) {
            const {runNativeSmoke} = await import('./nativeSmoke');
            await runNativeSmoke(runtime);
        } else if (runtime.benchmark) {
            const {runNativeBenchmark} = await import('./nativeBenchmark');
            await runNativeBenchmark(runtime);
        }
    }
}

function StartupFailure({needsUpdate = false}: {needsUpdate?: boolean}) {
    const [error, setError] = React.useState('');
    const quit = React.useCallback(() => {void closeApp().catch(error => setError(String(error)));}, []);
    React.useEffect(() => {
        if (!needsUpdate) return;
        const appearance = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
        document.documentElement.dataset.theme = appearance;
        void revealStartupWindow(appearance).catch(error => setError(String(error)));
    }, [needsUpdate]);
    React.useEffect(() => {
        if (!isTauri()) return;
        let disposed = false;
        let remove: (() => void) | undefined;
        void onCloseRequested(quit).then(unlisten => {
            if (disposed) unlisten(); else remove = unlisten;
        }).catch(error => setError(String(error)));
        return () => {disposed = true; remove?.();};
    }, [quit]);
    return <main className="startup-error" role="alert">
        <h1>{needsUpdate ? 'An update is needed to use MakeProject.' : 'MakeProject couldn’t open the interface.'}</h1>
        {needsUpdate ? <><p>The editor needs Safari 14.1 or newer. Install the available Safari or macOS updates, then reopen MakeProject.</p><p>Your template libraries have not been changed. You can continue using your previous MakeProject app.</p></> : <p>Your saved library is still on disk. Reload to try again.</p>}
        {!needsUpdate && <button className="primary-button" onClick={() => location.reload()}>Reload interface</button>}
        {(isTauri() || needsUpdate) && <button className="secondary-button" onClick={quit}>Quit MakeProject</button>}
        {error && <p>{error}</p>}
    </main>;
}

class StartupBoundary extends React.Component<React.PropsWithChildren, {failed: boolean}> {
    state = {failed: false};
    static getDerivedStateFromError() {return {failed: true};}
    componentDidCatch(error: Error) {
        console.error('MakeProject interface failed to initialize', error);
        const appearance = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
        void revealStartupWindow(appearance).catch(console.error);
    }
    render() {
        if (this.state.failed) return <StartupFailure />;
        return this.props.children;
    }
}

void start().catch(error => console.error('MakeProject startup diagnostics failed', error));
