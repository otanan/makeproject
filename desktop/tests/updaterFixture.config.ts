import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
import {resolve} from 'node:path';

export default defineConfig({
    root: resolve(import.meta.dirname, 'updater-fixture'),
    plugins: [react()],
    build: {outDir: resolve(import.meta.dirname, '../_AI/updater-ui-fixture'), emptyOutDir: true},
});
