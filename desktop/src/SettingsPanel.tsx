import {useEffect, useRef, useState, type KeyboardEvent} from 'react';
import {Icon} from './icons';
import {Editor} from './Editor';
import type {SavedState} from './workspaceState';
import type {LibraryLocationInfo} from './serviceTypes';
import './settings-panel.css';

const SETTINGS_SECTIONS = [
    {id: 'appearance', title: 'Appearance', icon: 'monitor'},
    {id: 'generation', title: 'Generation', icon: 'arrow'},
    {id: 'python', title: 'Python', icon: 'code'},
    {id: 'library', title: 'Library', icon: 'folder'},
] as const;

type SettingsSection = typeof SETTINGS_SECTIONS[number]['id'];

function FontSizeControl({label, value, onChange}: {label: string; value: number; onChange: (value: number) => void}) {
    const id = label.toLowerCase().replaceAll(' ', '-');
    return <div className="font-control settings-font-control" role="group" aria-label={`${label} controls`}>
        <button className="font-step-button" type="button" aria-label={`Decrease ${label.toLowerCase()}`}
            title={`Decrease ${label.toLowerCase()}`} disabled={value <= 8} onClick={() => onChange(Math.max(8, value - 1))}>
            <span aria-hidden="true">−</span>
        </button>
        <input id={id} aria-label={label} type="range" min="8" max="36" step="1" value={value}
            onChange={event => onChange(Number(event.target.value))} />
        <button className="font-step-button" type="button" aria-label={`Increase ${label.toLowerCase()}`}
            title={`Increase ${label.toLowerCase()}`} disabled={value >= 36} onClick={() => onChange(Math.min(36, value + 1))}>
            <span aria-hidden="true">+</span>
        </button>
        <output htmlFor={id} aria-label={`${label} value`}>{value} px</output>
    </div>;
}

interface SettingsPanelProps {
    state: SavedState;
    onChange: (patch: Partial<SavedState>) => void;
    libraryRoot?: string;
    location?: LibraryLocationInfo;
    onConfigureLocation?: (destination: string, mode: 'copy' | 'existing') => void;
    onChooseLibraryDirectory?: () => Promise<string | null>;
    onChooseDirectory?: () => Promise<string | null>;
    onChooseInterpreter?: () => Promise<string | null>;
    onRevealLibrary?: () => void | Promise<void>;
    onImport: () => void;
    onResetLayout: () => void;
    disabled?: boolean;
    theme?: 'light' | 'dark';
}

export function SettingsPanel({state, onChange, libraryRoot, location, onConfigureLocation, onChooseLibraryDirectory, onChooseDirectory, onChooseInterpreter,
    onRevealLibrary, onImport, onResetLayout, disabled = false, theme}: SettingsPanelProps) {
    const [activeSection, setActiveSection] = useState<SettingsSection>('appearance');
    const [pythonVisited, setPythonVisited] = useState(false);
    const contentRef = useRef<HTMLDivElement | null>(null);
    useEffect(() => {contentRef.current?.scrollTo({top: 0});}, [activeSection]);
    const sectionButtons = useRef<Partial<Record<SettingsSection, HTMLButtonElement | null>>>({});
    const selectSection = (section: SettingsSection) => {
        setActiveSection(section);
        if (section === 'python') setPythonVisited(true);
    };
    const navigateSections = (event: KeyboardEvent<HTMLButtonElement>, section: SettingsSection) => {
        const index = SETTINGS_SECTIONS.findIndex(item => item.id === section);
        let next = index;
        if (event.key === 'ArrowDown') next = (index + 1) % SETTINGS_SECTIONS.length;
        else if (event.key === 'ArrowUp') next = (index + SETTINGS_SECTIONS.length - 1) % SETTINGS_SECTIONS.length;
        else if (event.key === 'Home') next = 0;
        else if (event.key === 'End') next = SETTINGS_SECTIONS.length - 1;
        else return;
        event.preventDefault();
        const id = SETTINGS_SECTIONS[next].id;
        selectSection(id);
        sectionButtons.current[id]?.focus();
    };
    const [pickerBusy, setPickerBusy] = useState(false);
    const [error, setError] = useState('');
    const activeRoot = location?.root || libraryRoot || '';
    const [libraryDestination, setLibraryDestination] = useState(activeRoot);
    const [libraryMode, setLibraryMode] = useState<'copy' | 'existing'>(location?.available === false ? 'existing' : 'copy');
    useEffect(() => {setLibraryDestination(activeRoot);}, [activeRoot]);
    const locationDisabled = disabled || pickerBusy || !activeRoot;
    const destinationChanged = libraryDestination.trim().replace(/\/+$/, '') !== activeRoot.replace(/\/+$/, '');
    const latest = useRef(state);
    latest.current = state;
    const editorTheme = theme ?? (state.appearance === 'system' ? matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light' : state.appearance);
    const pick = async (kind: 'destination' | 'interpreter' | 'library') => {
        const choose = kind === 'destination' ? onChooseDirectory : kind === 'library' ? onChooseLibraryDirectory : onChooseInterpreter;
        if (!choose || pickerBusy) return;
        setPickerBusy(true);
        setError('');
        try {
            const path = await choose();
            if (path !== null) {
                if (kind === 'library') setLibraryDestination(path);
                else onChange(kind === 'destination' ? {defaultDestination: path}
                    : {settings: {...latest.current.settings, python_interpreter: path}});
            }
        } catch (reason) {
            setError(reason instanceof Error ? reason.message : String(reason));
        } finally {
            setPickerBusy(false);
        }
    };
    const reveal = async () => {
        setError('');
        try {await onRevealLibrary?.();}
        catch (reason) {setError(reason instanceof Error ? reason.message : String(reason));}
    };
    return <div className="settings-panel settings-navigation-layout">
        <div className="settings-navigation" role="tablist" aria-label="Settings sections" aria-orientation="vertical">
            {SETTINGS_SECTIONS.map(section => <button key={section.id} type="button" role="tab"
                id={`settings-tab-${section.id}`} aria-controls={`settings-panel-${section.id}`}
                aria-selected={activeSection === section.id} tabIndex={activeSection === section.id ? 0 : -1}
                data-autofocus={activeSection === section.id || undefined}
                ref={element => {sectionButtons.current[section.id] = element;}}
                onClick={() => selectSection(section.id)} onKeyDown={event => navigateSections(event, section.id)}>
                {section.id === 'python' ? <span className="settings-code-icon" aria-hidden="true">&lt;/&gt;</span>
                    : <Icon name={section.icon} size={17} />}
                <span>{section.title}</span>
            </button>)}
        </div>
        <div className="settings-content" ref={contentRef}>
            <section className="settings-section" role="tabpanel" id="settings-panel-appearance"
                aria-labelledby="settings-tab-appearance" hidden={activeSection !== 'appearance'} tabIndex={0}>
                <header className="settings-section-header"><h3>Appearance</h3><p>Theme, text size and workspace layout.</p></header>
                <div className="settings-row">
                    <div><h3>Appearance</h3><p>System follows your Mac’s light or dark setting.</p></div>
                    <div className="segmented" role="group" aria-label="Appearance">{(['system', 'light', 'dark'] as const).map(mode => <button
                        key={mode} aria-pressed={state.appearance === mode}
                        onClick={() => onChange({appearance: mode})}>
                        <Icon name={mode === 'system' ? 'monitor' : mode === 'light' ? 'sun' : 'moon'} size={15} />
                        {mode[0].toUpperCase() + mode.slice(1)}
                    </button>)}</div>
                </div>
                <div className="settings-row">
                    <div><h3>Interface text size</h3><p>Applies to panels, menus and dialogs.</p></div>
                    <FontSizeControl label="Interface text size" value={state.uiFontSize} onChange={uiFontSize => onChange({uiFontSize})} />
                </div>
                <div className="settings-row">
                    <div><h3>Editor text size</h3><p>Applies to source editors and generated content.</p></div>
                    <FontSizeControl label="Editor text size" value={state.fontSize} onChange={fontSize => onChange({fontSize})} />
                </div>
                <div className="settings-row">
                    <div><h3>Panel sizes</h3><p>Drag the dividers, or focus one and use arrow keys.</p></div>
                    <button className="secondary-button" onClick={onResetLayout}>Reset layout</button>
                </div>
            </section>
            <section className="settings-section" role="tabpanel" id="settings-panel-generation"
                aria-labelledby="settings-tab-generation" hidden={activeSection !== 'generation'} tabIndex={0}>
                <header className="settings-section-header"><h3>Generation</h3><p>Choose where new projects and exports begin.</p></header>
                <div className="settings-block">
                    <label htmlFor="default-destination"><h3>Default destination folder</h3></label>
                    <p>Start new generation and export dialogs here. You can choose a different folder each time.</p>
                    <div className="settings-path-control"><input id="default-destination" aria-label="Default destination folder" placeholder="Choose each time"
                        value={state.defaultDestination} onChange={event => onChange({defaultDestination: event.target.value})} />
                        {onChooseDirectory && <button className="secondary-button" disabled={pickerBusy} onClick={() => void pick('destination')}>Choose folder…</button>}
                    </div>
                </div>
            </section>
            <section className="settings-section settings-python-section" role="tabpanel" id="settings-panel-python"
                aria-labelledby="settings-tab-python" hidden={activeSection !== 'python'} tabIndex={0}>
                <header className="settings-section-header"><h3>Python</h3><p>Interpreter and shared helpers for templates and tokens.</p></header>
                <div className="settings-block">
                    <label htmlFor="python-interpreter"><h3>Python interpreter</h3></label>
                    <p>Leave empty to use bundled Python. Choose an executable to use your own packages.</p>
                    <div className="settings-path-control"><input id="python-interpreter" aria-label="Python interpreter" placeholder="Bundled Python"
                        value={state.settings.python_interpreter} disabled={disabled}
                        onChange={event => onChange({settings: {...latest.current.settings, python_interpreter: event.target.value}})} />
                        {onChooseInterpreter && <button className="secondary-button" disabled={pickerBusy || disabled} onClick={() => void pick('interpreter')}>Choose interpreter…</button>}
                    </div>
                </div>
                <div className="settings-block settings-preamble-block">
                    <h3 id="python-preamble-heading">Python preamble</h3>
                    <p>Imports and helpers available to inline Python and custom Python tokens. Save changes to keep these with your library.</p>
                    <div className="settings-preamble-editor" data-testid="python-preamble-editor" aria-labelledby="python-preamble-heading">
                        {pythonVisited && <Editor path="settings/preamble.py" language="python" ariaLabel="Python preamble" value={state.settings.python_preamble}
                            fontSize={state.fontSize} theme={editorTheme} readOnly={disabled}
                            onChange={value => onChange({settings: {...latest.current.settings, python_preamble: value}})} />}
                    </div>
                </div>
            </section>
            <section className="settings-section" role="tabpanel" id="settings-panel-library"
                aria-labelledby="settings-tab-library" hidden={activeSection !== 'library'} tabIndex={0}>
                <header className="settings-section-header"><h3>Library</h3><p>Manage your library location and import existing templates.</p></header>
                <div className="settings-block">
                    <h3>Library location</h3>
                    <p>Your templates, Python settings and recovery drafts are stored here.</p>
                    <div className="settings-library-location"><code aria-label="Active library folder">{activeRoot || 'Opening library…'}</code>
                        {onRevealLibrary && <button className="secondary-button" disabled={locationDisabled} onClick={() => void reveal()}>Show in Finder</button>}
                    </div>
                </div>
                {onConfigureLocation && <fieldset className="settings-library-change" disabled={locationDisabled}>
                    <legend>Change library folder</legend>
                    <label className="settings-library-path-label" htmlFor="library-folder">Folder</label>
                    <div className="settings-path-control"><input id="library-folder" aria-label="Library folder" spellCheck={false}
                        placeholder="Choose a folder for your library" value={libraryDestination}
                        onChange={event => setLibraryDestination(event.target.value)} />
                        {onChooseLibraryDirectory && <button className="secondary-button" type="button" onClick={() => void pick('library')}>Choose library folder…</button>}
                    </div>
                    <button className="text-button settings-library-default" type="button"
                        disabled={!location?.defaultRoot || libraryDestination === location.defaultRoot}
                        onClick={() => {if (location?.defaultRoot) {setLibraryDestination(location.defaultRoot); setLibraryMode('existing');}}}>Use default folder</button>
                    <div className="settings-library-modes" role="radiogroup" aria-label="Library folder action">
                        <label className="settings-library-mode"><input type="radio" name="library-folder-mode" value="copy"
                            disabled={location?.available === false} checked={libraryMode === 'copy'} onChange={() => setLibraryMode('copy')} />
                            <span><strong>Copy current library</strong><span>Copy the complete library, including templates, settings and recovery drafts. Your original folder stays available.</span></span>
                        </label>
                        <label className="settings-library-mode"><input type="radio" name="library-folder-mode" value="existing"
                            checked={libraryMode === 'existing'} onChange={() => setLibraryMode('existing')} />
                            <span><strong>Open existing library</strong><span>Use the library already in this folder, including its own settings and recovery drafts.</span></span>
                        </label>
                    </div>
                    <div className="settings-library-apply"><span>You’ll review this change before switching.</span>
                        <button className="secondary-button" type="button" disabled={!libraryDestination.trim() || !destinationChanged}
                            onClick={() => onConfigureLocation(libraryDestination.trim(), libraryMode)}>Review folder change…</button>
                    </div>
                </fieldset>}
                <div className="settings-row">
                    <div><h3>Import from MakeProject 2</h3><p>Copy templates and Python settings from the older app. The originals stay in place, and your current library is backed up before it is replaced.</p></div>
                    <button className="secondary-button" disabled={disabled || location?.available === false} onClick={onImport}>Import a copy…</button>
                </div>
            </section>
            {error && <p className="form-error" role="alert">{error}</p>}
        </div>
    </div>;
}
