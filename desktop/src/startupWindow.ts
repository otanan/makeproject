import {invoke, isTauri} from '@tauri-apps/api/core';

/** Native readiness is idempotent, including retries and appearance changes. */
export async function revealStartupWindow(appearance: 'dark' | 'light') {
    if (isTauri()) await invoke('frontend_ready', {appearance});
}
