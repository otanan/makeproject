export interface Release {
    version: string;
    date: string;
    title: string;
    changes: string[];
}

export const CURRENT_VERSION = '3.0.0';

// Public release history. Keep this aligned with the root CHANGELOG.md.
export const RELEASES: readonly Release[] = [
    {
        "version": "3.0.0",
        "date": "2026-12-07",
        "title": "A new MakeProject workspace",
        "changes": [
            "A redesigned Mac app with the familiar project workflow, resizable panels and light, dark or system appearance.",
            "An improved editor with multiple cursors, find and replace, autocomplete, and language-aware highlighting inside project templates.",
            "A searchable custom-token library with one focused editor, Text and Python modes, and a resizable list.",
            "Minimize File templates and Custom tokens to the tab bar, then reopen them at their previous size with edits and cursor positions retained.",
            "Resizable Settings with separate Appearance, Generation, Python and Library tabs, and plus/minus controls for text sizes.",
            "Keep templates, tokens, Python settings, recovery drafts and backups together in one movable library folder.",
            "On first launch, choose a copy of your older MakeProject or Lab library. Original files stay in place, including custom template locations.",
            "Choose Overwrite, Keep both or Cancel when importing files that already exist, with backups of replaced files.",
            "Preview images, SVGs and PDFs; jump directly from errors to source lines; and undo library changes without losing text drafts.",
            "A smoother startup, steady preamble editing, and recovery of unsaved work between launches.",
            "Search this dated release history to find features and fixes from the current and earlier public versions."
        ]
    },
    {
        "version": "2.7.7",
        "date": "2026-12-02",
        "title": "MakeProject 2.7.7",
        "changes": [
            "Browse What's New as one scrolling history with clear date sections and individual version headings.",
            "Search release notes by feature, fix, version, or date, and jump directly to a date.",
            "The resizable history window follows the approved preview, with an installed-version marker and matching light and dark appearances."
        ]
    },
    {
        "version": "2.7.6",
        "date": "2026-12-02",
        "title": "MakeProject 2.7.6",
        "changes": [
            "Read what's new in the update prompt before downloading and installing.",
            "Open Help → What's New to browse the release history by version, even offline.",
            "Update prompts show the installed and available versions together.",
            "Release notes ship inside the app, and builds check that the current version has a changelog entry."
        ]
    },
    {
        "version": "2.7.5",
        "date": "2026-12-02",
        "title": "MakeProject 2.7.5",
        "changes": [
            "Dragging highlights the destination's file peers together and names the destination in a quiet footer.",
            "Empty folders highlight their folder header, while the \"Empty folder\" label stays neutral.",
            "A smaller, neutral drag label leaves the destination visible.",
            "New Template and New Folder buttons no longer highlight or accept dropped files.",
            "Drag feedback follows the correct destination while the list scrolls under a stationary pointer."
        ]
    },
    {
        "version": "2.7.4",
        "date": "2026-12-02",
        "title": "MakeProject 2.7.4",
        "changes": [
            "New Project canopy app icon, with crisp macOS icon sizes for the Dock and Finder."
        ]
    },
    {
        "version": "2.7.3",
        "date": "2026-12-01",
        "title": "MakeProject 2.7.3",
        "changes": [
            "Folder guide lines stay connected through expanded subfolders in the generated-files preview.",
            "Guides remain readable on selected rows and drag destinations in both appearances."
        ]
    },
    {
        "version": "2.7.2",
        "date": "2026-11-30",
        "title": "MakeProject 2.7.2",
        "changes": [
            "Click an error or warning's source location to open the relevant template at the reported line.",
            "Error navigation reveals nested files and preserves drafts, focus, and undo history.",
            "Nested template errors point to the innermost source, with original YAML line numbers."
        ]
    },
    {
        "version": "2.7.1",
        "date": "2026-11-30",
        "title": "MakeProject 2.7.1",
        "changes": [
            "Choose System, Light, or Dark appearance in Settings. System follows macOS changes live.",
            "Settings opens 40% larger, remains resizable, and fits smaller displays.",
            "The sidebar's color boundary now meets its resize divider without a contrasting strip."
        ]
    },
    {
        "version": "2.7.0",
        "date": "2026-11-30",
        "title": "MakeProject 2.7.0",
        "changes": [
            "Quiet refinement brings flat panes, restrained dividers, calmer colors, and consistent system typography.",
            "Compact tabs, a top-toolbar Generate project action, and filename headers make the workspace easier to scan.",
            "All six panel dividers remain resizable and remember their positions; the project sidebar can grow wider.",
            "Settings and dialogs follow the same light and dark styling as the workspace."
        ]
    },
    {
        "version": "2.6.1",
        "date": "2026-11-30",
        "title": "MakeProject 2.6.1",
        "changes": [
            "Autocomplete updates in place as you type without disappearing between keystrokes.",
            "Folder renaming requires a quick double-click on its name or icon; slower clicks simply toggle the folder.",
            "Disclosure arrows, guide gutters, and counts toggle folders without starting rename."
        ]
    },
    {
        "version": "2.6.0",
        "date": "2026-11-30",
        "title": "MakeProject 2.6.0",
        "changes": [
            "Renaming or moving templates and folders updates their literal YAML references, including unsaved project drafts.",
            "Empty folders show an indented Empty folder row.",
            "Generated files use the same guided tree styling as the template libraries.",
            "Folder toggles reuse existing rows for a faster response.",
            "New names receive keyboard focus, and duplicating a template opens its suggested name for editing.",
            "New project templates include a working Contact Email field and an inline Python example.",
            "Autocomplete leaves the current line visible and stays within the screen edges.",
            "Mistyped template keywords show an actionable correction and source line."
        ]
    },
    {
        "version": "2.5.0",
        "date": "2026-11-30",
        "title": "MakeProject 2.5.0",
        "changes": [
            "Preview SVGs, images, and PDFs in the file-template library and generated files.",
            "Drag files and whole folders between nested folders in either template library.",
            "Copy files and folders from Finder into File Templates, preserving originals and keeping both copies on name conflicts.",
            "Right-click a folder to create a nested folder.",
            "Single-click anywhere on a folder row to expand or collapse it.",
            "File imports run in the background and preserve unnamed drafts."
        ]
    },
    {
        "version": "2.4.1",
        "date": "2026-11-30",
        "title": "MakeProject 2.4.1",
        "changes": [
            "Guided folder trees with connecting lines, nested indentation, consistent icons, and recursive file counts.",
            "Left and Right arrow navigation for folders and their children.",
            "Unsaved markers no longer shift filenames out of alignment.",
            "Renaming nested folders preserves their parent path and descendant state."
        ]
    },
    {
        "version": "2.4.0",
        "date": "2026-11-29",
        "title": "MakeProject 2.4.0",
        "changes": [
            "Context-aware autocomplete for YAML keywords, file and folder templates, project templates, tokens, and Python snippets.",
            "Filename-aware syntax highlighting, local Find, and common VS Code editor shortcuts.",
            "Inline Python expressions inside file templates, including spaced delimiters and nested braces.",
            "Background previews and project generation, cancellation, library caching, and editing responsiveness.",
            "Template writes, binary-file handling, and recovery from failed updates."
        ]
    }
];
