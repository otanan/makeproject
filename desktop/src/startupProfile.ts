import {invoke} from '@tauri-apps/api/core';
import type {editor} from 'monaco-editor/editor/editor.api';
import type {SavedState} from './workspaceState';

const marks: Record<string, number> = {};
const editorDurations: number[] = [];
const styleViolations: {directive: string; blocked: string; policy: string}[] = [];
// Register before Editor/Monaco initialize. Native CSP differs from the browser
// preview, and a blocked dynamic stylesheet must not pass a readiness check.
document.addEventListener('securitypolicyviolation', event => {
    if (!event.effectiveDirective.startsWith('style-src')) return;
    const entry = {directive: event.effectiveDirective, blocked: event.blockedURI, policy: event.originalPolicy};
    if (styleViolations.length < 12 && !styleViolations.some(item => JSON.stringify(item) === JSON.stringify(entry))) styleViolations.push(entry);
});
export function markStartup(name: string) {
    if (!(name in marks)) marks[name] = performance.now();
}
export function recordStartupEditor(duration: number) {
    if (editorDurations.length < 12) editorDurations.push(duration);
}

interface ProfileApp {
    getLibraryReady(): boolean;
    getPending(): boolean;
    getResult(): {error?: unknown; tree?: unknown[]} | null;
    getState(): SavedState;
    restoreState(state: SavedState): void;
}
const host = window as unknown as {
    __MAKEPROJECT_LAB__?: ProfileApp;
    __makeprojectEditors?: Map<string, editor.IStandaloneCodeEditor>;
};
const delay = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));

export function inspectEditor(testId: string) {
    const root = document.querySelector<HTMLElement>(`[data-testid="${testId}"] .monaco-editor`);
    if (!root) return {present: false, positioned: false, syntaxColored: false};
    const lines = [...root.querySelectorAll<HTMLElement>('.view-lines > .view-line')].slice(0, 6);
    // WebKit also has a zero-width textAreaCover.line-numbers outside the gutter.
    const number = root.querySelector<HTMLElement>('.margin-view-overlays .line-numbers');
    const margin = root.querySelector<HTMLElement>('.margin');
    const lineMetrics = lines.map(line => {
        const css = getComputedStyle(line);
        return {
            top: Math.round(line.getBoundingClientRect().top - root.getBoundingClientRect().top),
            inlineTop: line.style.top,
            computedTop: css.top,
            position: css.position,
            height: Math.round(line.getBoundingClientRect().height),
            lineHeight: css.lineHeight,
        };
    });
    const colors = [...new Set([...root.querySelectorAll<HTMLElement>('.view-line [class*="mtk"]')]
        .filter(span => Boolean(span.textContent?.trim()))
        .map(span => getComputedStyle(span).color))];
    const positioned = lineMetrics.length >= 2
        && lineMetrics.every((line, index) => line.position === 'absolute' && line.height > 0
            && line.computedTop === line.inlineTop
            && (!index || line.top >= lineMetrics[index - 1].top + lineMetrics[index - 1].height - 1))
        && Boolean(number && getComputedStyle(number).position === 'absolute' && getComputedStyle(number).textAlign === 'right');
    return {
        present: true, positioned, syntaxColored: colors.length >= 2, colors,
        lines: lineMetrics,
        lineNumber: number ? {
            position: getComputedStyle(number).position, alignment: getComputedStyle(number).textAlign,
            color: getComputedStyle(number).color, classes: number.className,
            ancestors: [number.parentElement?.className, number.parentElement?.parentElement?.className],
            bounds: {left: number.getBoundingClientRect().left, width: number.getBoundingClientRect().width},
        } : null,
        margin: margin ? {position: getComputedStyle(margin).position, background: getComputedStyle(margin).backgroundColor} : null,
    };
}

function inspectRendering() {
    return {
        appearance: document.documentElement.dataset.theme,
        visibility: document.visibilityState,
        project: inspectEditor('yaml-editor'),
        file: inspectEditor('file-editor'),
        output: inspectEditor('output-editor'),
    };
}

async function settledRendering() {
    const deadline = performance.now() + 2000;
    let snapshot = inspectRendering();
    while (performance.now() < deadline) {
        if (snapshot.project.positioned && snapshot.project.syntaxColored) return snapshot;
        await delay(25);
        snapshot = inspectRendering();
    }
    return snapshot;
}

async function waitForResourceState(test: () => boolean) {
    const deadline = performance.now() + 2000;
    while (!test() && performance.now() < deadline) await delay(20);
    return test();
}

async function inspectResourceToggle(path: string) {
    const content = document.getElementById('resource-content')!;
    const project = document.querySelector<HTMLElement>('.yaml-pane')!;
    const pane = document.querySelector<HTMLElement>('.library-pane')!;
    const key = `source/files/${path}`;
    await waitForResourceState(() => Boolean(host.__makeprojectEditors?.has(key))
        && inspectEditor('file-editor').positioned && inspectEditor('file-editor').syntaxColored);
    const fileEditor = host.__makeprojectEditors?.get(key);
    if (!fileEditor) throw new Error('The resource editor did not mount for the native panel check.');
    fileEditor.setPosition({lineNumber: 3, column: 5});
    const before = {
        model: fileEditor.getModel(),
        position: fileEditor.getPosition(),
        value: fileEditor.getValue(),
        scroll: fileEditor.getScrollTop(),
        projectHeight: project.clientHeight,
        paneHeight: pane.clientHeight,
        ratio: host.__MAKEPROJECT_LAB__!.getState().layout.main,
    };
    document.querySelector<HTMLButtonElement>('[aria-label="Minimize resource panel"]')!.click();
    const collapsed = await waitForResourceState(() => content.hidden && content.inert
        && project.clientHeight > before.projectHeight + 100 && pane.clientHeight === 42);
    // Reopen through the always-visible tab, as in the approved design.
    document.getElementById('resource-tab-files')!.click();
    const reopened = await waitForResourceState(() => !content.hidden && !content.inert
        && Math.abs(pane.clientHeight - before.paneHeight) <= 1
        && inspectEditor('file-editor').positioned && inspectEditor('file-editor').syntaxColored);
    const after = inspectEditor('file-editor');
    return {
        collapsed,
        reopened,
        dimensionsRestored: Math.abs(project.clientHeight - before.projectHeight) <= 1
            && host.__MAKEPROJECT_LAB__!.getState().layout.main === before.ratio,
        editorRetained: host.__makeprojectEditors?.get(key) === fileEditor && fileEditor.getModel() === before.model,
        stateRetained: fileEditor.getValue() === before.value
            && JSON.stringify(fileEditor.getPosition()) === JSON.stringify(before.position)
            && fileEditor.getScrollTop() === before.scroll,
        rendering: after,
    };
}

async function checkNativeRendering() {
    const initial = {immediate: inspectRendering(), settled: await settledRendering()};
    const original = host.__MAKEPROJECT_LAB__!.getState();
    const switches = [];
    const resources = [];
    // Exercise the normal model-switch path in an ephemeral copy of the isolated
    // startup fixture. No editor.render/layout calls may conceal bad CSS.
    try {
            for (const [index, appearance] of (['light', 'dark'] as const).entries()) {
                const next = structuredClone(original);
                next.appearance = appearance;
                next.resourcesCollapsed = false;
                next.project = `__render_check_${index}.yaml`;
                next.file = `__resource_check_${index}.typ`;
                next.workspace.files[next.file] = '// Native resource rendering fixture\n#set page(paper: "a4")\n#let heading = "Resource panel"\n= A heading\n#text(heading)\n';
                next.workspace.projects[next.project] = `# Native rendering fixture ${index}\n- folder: Render check\n  contents:\n    - file: result.txt\n      content: |\n        Rendered output\n        Another line\n`;
                host.__MAKEPROJECT_LAB__!.restoreState(next);
                const deadline = performance.now() + 2000;
                while (performance.now() < deadline && (host.__MAKEPROJECT_LAB__!.getState().project !== next.project
                    || !host.__makeprojectEditors?.has(`source/projects/${next.project}`)
                    || document.documentElement.dataset.theme !== appearance)) await delay(10);
                const immediate = inspectRendering();
                const settled = await settledRendering();
                switches.push({appearance, modelChanged: host.__makeprojectEditors?.has(`source/projects/${next.project}`) ?? false, immediate, settled});
                resources.push({appearance, ...await inspectResourceToggle(next.file)});
            }
            const gutter = document.querySelector('[data-testid="yaml-editor"] .margin-view-overlays .line-numbers');
            const sheets = [...document.styleSheets].map(sheet => {
                const gutterRules: {selector: string; alignment: string; matches: boolean}[] = [];
                let ruleCount = 0;
                const inspect = (rules: CSSRuleList) => {
                    for (const rule of rules) {
                        ruleCount++;
                        if (rule instanceof CSSStyleRule && rule.selectorText.includes('line-numbers')) {
                            gutterRules.push({selector: rule.selectorText, alignment: rule.style.textAlign, matches: !!gutter?.matches(rule.selectorText)});
                        }
                        if ('cssRules' in rule) inspect((rule as CSSGroupingRule).cssRules);
                    }
                };
                inspect(sheet.cssRules);
                return {external: Boolean(sheet.href), disabled: sheet.disabled, ruleCount, gutterRules};
            });
            return {
                checks: {
                    initialPositioning: initial.settled.project.positioned,
                    initialSyntaxColors: initial.settled.project.syntaxColored,
                    templateSwitches: switches.every(item => item.modelChanged && item.settled.project.positioned && item.settled.project.syntaxColored),
                    lightAndDark: switches.every(item => item.settled.appearance === item.appearance),
                    themeSyntaxColors: switches.every(item => {
                        const colors = item.settled.project.colors ?? [];
                        const expected = item.appearance === 'dark'
                            ? ['rgb(133, 137, 146)', 'rgb(197, 165, 214)']
                            : ['rgb(119, 123, 131)', 'rgb(135, 84, 160)'];
                        return expected.every(color => colors.includes(color));
                    }),
                    noStyleCspViolations: styleViolations.length === 0,
                    resourcePanelCollapses: resources.every(item => item.collapsed),
                    resourcePanelRestores: resources.every(item => item.reopened && item.dimensionsRestored),
                    resourceEditorRetained: resources.every(item => item.editorRetained && item.stateRetained),
                    resourceEditorRendering: resources.every(item => item.rendering.positioned && item.rendering.syntaxColored),
                },
                initial, switches, resources, styleViolations, sheets,
            };
    } finally {
        // The probe uses only an isolated fixture. Restore even on failure so
        // diagnostic selection/layout changes cannot leak into another check.
        host.__MAKEPROJECT_LAB__!.restoreState(original);
    }
}

/** Opt-in, hidden native measurement; never changes the adopted workspace. */
export async function reportStartup(runtime: Record<string, unknown>) {
    if (!runtime.startup_profile) return;
    let phase = 'waiting-for-startup';
    let finished = false;
    let baseline: Record<string, unknown> | undefined;
    const fallback = () => ({marks: {...marks}, editorDurations: [...editorDurations], styleViolations});
    const finish = async (report: Record<string, unknown>) => {
        if (finished) return;
        finished = true;
        try {
            await invoke('startup_report', {report});
        } finally {
            // A failed diagnostic must not leave an invisible test app running.
            await invoke('close_app');
        }
    };
    // Native profiling disables background throttling. This also bounds checks
    // if a model never renders; a DOM failure still produces a useful report.
    const watchdog = setTimeout(() => {
        void finish({...baseline ?? fallback(), phase, error: 'Native rendering profile exceeded 12 seconds'})
            .catch(error => console.error('Startup profile reporting failed', error));
    }, 12000);
    try {
        const deadline = performance.now() + 10000;
        while (performance.now() < deadline && !finished) {
            const app = host.__MAKEPROJECT_LAB__;
            if (app?.getLibraryReady() && !app.getPending() && app.getResult()
                && host.__makeprojectEditors && host.__makeprojectEditors.size >= 2) {
                markStartup('ready');
                // Freeze baseline measurements before the rendering regression checks.
                baseline = {
                    marks: {...marks}, editorDurations: [...editorDurations], editorCount: editorDurations.length,
                    timeOrigin: performance.timeOrigin,
                    navigation: performance.getEntriesByType('navigation')[0]?.toJSON(),
                    previewError: Boolean(app.getResult()?.error),
                    readyState: document.readyState,
                };
                phase = 'checking-rendering';
                const rendering = await checkNativeRendering();
                await finish({...baseline, rendering});
                return;
            }
            await delay(10);
        }
        await finish({...fallback(), phase, error: 'Timed out waiting for library, editors and first preview'});
    } catch (error) {
        await finish({...baseline ?? fallback(), phase, renderingError: String(error)});
    } finally {
        clearTimeout(watchdog);
    }
}
