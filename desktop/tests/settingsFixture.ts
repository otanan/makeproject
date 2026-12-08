import {expect, type Page} from '@playwright/test';

export async function settingsSection(page: Page, name: 'Appearance' | 'Generation' | 'Python' | 'Library') {
    const dialog = page.getByRole('dialog', {name: 'Settings', exact: true});
    await dialog.getByRole('tab', {name, exact: true}).click();
    await expect(dialog.getByRole('tabpanel', {name, exact: true})).toBeVisible();
    if (name === 'Python') {
        await expect.poll(() => page.evaluate(() => (window as any).__makeprojectEditors?.has('source/settings/preamble.py'))).toBe(true);
    }
}
