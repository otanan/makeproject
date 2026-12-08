import {defineConfig} from '@playwright/test';

export default defineConfig({
    testDir: './tests',
    testMatch: '**/*.spec.ts',
    fullyParallel: false,
    workers: 1,
    timeout: 30000,
    outputDir: '_AI/test-results',
    reporter: [['list'], ['json', {outputFile: '_AI/browser-test-results.json'}]],
    use: {
        baseURL: process.env.MAKEPROJECT_LAB_TEST_URL || 'http://127.0.0.1:1420',
        viewport: {width: 1440, height: 960},
        colorScheme: 'dark',
        launchOptions: {executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'},
        screenshot: 'only-on-failure',
    },
});
