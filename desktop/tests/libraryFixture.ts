import {expect, type APIRequestContext} from '@playwright/test';
import {INITIAL_WORKSPACE} from '../src/fixtures';

/** Reset only a host explicitly started with a disposable test library. */
export async function resetLibrary(request: APIRequestContext) {
    const healthResponse = await request.get('/api/health');
    const health = await healthResponse.json();
    expect(health.isolated_tests, 'Refusing to reset a normal browser library').toBe(true);
    expect(health.library_data_dir).toMatch(/^(\/private)?\/tmp\//);
    const call = async (action: string, payload: Record<string, unknown> = {}) => {
        const response = await request.post('/api/library', {
            headers: {Origin: new URL(healthResponse.url()).origin},
            data: {version: 1, action, ...payload},
        });
        expect(response.ok()).toBe(true);
        const result = await response.json();
        expect(result.ok, result.error?.message).toBe(true);
        return result.data;
    };
    const snapshot = await call('load', {seed: INITIAL_WORKSPACE});
    await call('save', {
        workspace: INITIAL_WORKSPACE,
        expectedRevision: snapshot.revision,
        settings: {python_interpreter: '', python_preamble: '', custom_tokens: {}},
    });
    await call('session', {state: {}});
}
