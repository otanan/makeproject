import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
import {previewBridge} from './scripts/previewBridge.ts';

export default defineConfig({
    plugins: [react(), previewBridge(), {
        name: 'monaco-development-reload',
        handleHotUpdate({file, server}) {
            // Monaco owns models/providers outside React. Reload when its adapter
            // changes so Fast Refresh cannot leave duplicate global registrations.
            if (/\/src\/(Editor\.tsx|editorLanguage\.ts|editorCompletions\.ts)$/.test(file)) {
                server.ws.send({type: 'full-reload'});
                return [];
            }
        },
    }],
    clearScreen: false,
    server: {
        port: 1420,
        strictPort: true,
        watch: {ignored: ['**/src-tauri/**', '**/_AI/**', '**/backend/**']},
    },
    preview: {
        port: 1420,
        strictPort: true,
    },
    build: {target: 'safari14', chunkSizeWarningLimit: 1800},
});
