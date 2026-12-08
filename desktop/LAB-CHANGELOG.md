# Changelog

## 0.7.8 — 2026-12-07

- Minimize the lower resource panel to its existing tab bar with a quiet chevron, matching the approved interactive design A. Click either tab to reopen at the previous size.
- Retain mounted editors, edits, undo history, cursor, scrolling, search and selections when collapsing. Keep expanded panels resizable and remember the collapsed state between launches.
- Toggle from View or Command-J. Hidden resources leave keyboard navigation; file-error jumps and completed imports reopen the panel automatically.

## 0.7.7 — 2026-12-04

- Review name conflicts for Finder drops, file pickers and browser drops before importing any files. Choose Overwrite, Keep both or Cancel instead of silently creating numbered copies.
- Reuse the generation/export conflict controls for batches, with explicit choices for every conflict. Folders and incompatible item types can be kept under new names without deleting their contents.
- Preserve existing path spelling and template references when overwriting a file, retain a backup, and keep unrelated unsaved template and Python settings intact.

## 0.7.6 — 2026-12-03

- Keep the Python preamble editor on the same document while saving instead of switching to a separate read-only preview and back. Preserve cursor, scrolling, folding and undo history on successful and failed saves.
- Keep the Settings save-status area the same size so a completed save does not move the footer.
- Separate temporary editing locks from document identity and update the editor theme only when the appearance changes.

## 0.7.5 — 2026-12-03

- Organize Settings into Appearance, Generation, Python and Library tabs with keyboard navigation and retained edits.
- Add minus and plus buttons beside each text-size slider for one-pixel adjustments within the existing limits.
- Resize Settings with its right edge, bottom edge or corner; support keyboard resizing and remember dimensions while fitting smaller windows.
- Give the interpreter and Python preamble their own tab, with an editor that grows with the dialog.

## 0.7.4 — 2026-12-03

- Restore syntax highlighting, line-number alignment and line spacing in the packaged macOS app, including during template switches.
- Move startup fallback styling into the external stylesheet so the packaged security policy continues to permit Monaco's generated styling. Keep the security policy and startup lifecycle unchanged.
- Add rendering regressions under the packaged style policy and native WebKit diagnostics for syntax colors, geometry and template switches in light and dark modes.

## 0.7.3 — 2026-12-03

- Open the window once the workspace is ready, avoiding the blank white flash during startup.
- Load the saved library before constructing editors so startup does not create and replace editors for sample data.
- Start the first preview immediately while preserving the typing debounce for smooth editing.
- Restore focus as token naming dialogs close, so a delayed focus change cannot interrupt typing or editor shortcuts.

## 0.7.2 — 2026-12-03

- Replace the stacked custom-token editors with the approved Token library layout: a searchable alphabetical list beside one editor, using the same surfaces and spacing as File templates.
- Show each token's type in the list and provide a type selector, actions menu and Copy reference button for the selected token. Both Text and Python values use the shared Monaco editor.
- Create tokens from the plus button; rename, duplicate and delete through the editor actions or right-click menu, with focused naming dialogs.
- Resize the token list, scroll it independently and activate tokens immediately with arrow keys, Home or End. Keep selection and edits when switching between resource tabs.

## 0.7.1 — 2026-12-03

- Highlight inline `content: |` blocks using the preceding file's language, including Typst, through Monaco's native embedded-language support.
- Make custom-token editors fill the pane, distinguish their editing surface, size short snippets compactly, and pass scrolling to the token list at editor boundaries. Editors remain vertically resizable.
- Activate files immediately when navigating the project, file-template and generated-file trees with arrow keys, Home or End.

## 0.7.0 — 2026-12-03

- Complete the remaining Tauri workflow port while retaining the separate Lab app and library.
- Undo/redo deleted project and file templates, folders, and custom-token edits. Restore saved bytes and unsaved drafts separately; collision and stale-revision checks protect newer changes.
- Add a searchable, keyboard-accessible Move to dialog using the existing reference-refactoring transactions.
- Add shared image Fit/zoom/pan controls and PDF page navigation. Locally render TIFF, HEIC/HEIF, ICO, ICNS and SVGZ without rewriting original assets.
- Replace binary base64 workspace snapshots with immutable disk-backed assets and chunked uploads, removing the former whole-library binary transport bottleneck.
- Detect external edits on focus and offer explicit Reload without discarding drafts automatically. Import portable appearance, font-size and default-output preferences from PyQt.
- Add signed update check/download/cancel/install with progress, release notes, saved-work barriers, reversible worker shutdown and a retained previous app. The public Lab signing key and feed are not configured in this local build; no stable PyQt update channel is changed.


## 0.6.0 — 2026-12-03

- Generate a file template directly from its context menu, with a chosen output name and the current Details, custom tokens and Python preamble. Text is rendered; binary files are copied unchanged.
- Persist closed folders separately for each library tree and each project's generated tree, including library renames, moves and duplicates.
- Use Monaco for Python token values and the shared preamble. Rename and duplicate custom tokens with focused naming dialogs; token rename retains PyQt's manual reference-update behavior.
- Prepare and cryptographically verify signed Lab release artifacts locally. Automatic installation and a public feed are still not connected.

## 0.5.0 — 2026-12-02

- One library folder contains project and file templates, Python settings, drafts and recovery copies.
- Settings can copy a complete library to a new/empty folder or open an existing Lab library. Original folders are retained. Opening another library saves current edits first; copying retains separate saved files and unsaved drafts.
- Library switches reject stale writes from other windows, reconcile lost responses and clear editor undo histories across libraries.
- Window size, position and maximized state are restored, with offscreen geometry constrained to the available display.
- Local update-artifact checks document the remaining signed release-channel work. Automatic updates are not connected yet.

## 0.4.0 — December 2, 2026

- Added progress and cancellation to project generation, with frozen output
  snapshots and review of existing files before replace, skip or keep-both.
- Existing output folders merge. Cancelled or failed writes roll back changes;
  concurrent external edits are preserved with recovery locations when needed.
- Added generation of individual files/folders from the generated tree, and
  source exports from either template library, including binary and empty folders.
- Expanded Settings with a default destination, independent interface/editor text
  sizes, a Python executable picker and Show in Finder for the Lab library.
- Added native File/Edit/View/Window/Help menus and Monaco-aware editing commands.
- Added a scrollable release history grouped by date for the separate Lab channel.

Custom library locations, window-state persistence, signed update distribution
and final native/performance acceptance remain pending. The PyQt app is unchanged.

## 0.3.0 — December 2, 2026

- Added context menus for nested project and file-template libraries: create,
  rename, duplicate, delete, import, and Reveal in Finder.
- Rename and move now update YAML template references in saved projects and open
  drafts independently. Unrelated text edits remain unsaved.
- Added internal drag-and-drop with shared destination tint, folder targets,
  root moves, and cancellation; controls and empty labels never become targets.
- Added Finder file/folder drops and native import pickers, with nested and empty
  folders, binary files, and keep-both handling for existing names.
- Added matching browser imports for the shared review interface.
- Kept editor models, selections and undo history when files move or change names.
- Structural actions persist immediately and atomically preserve the updated
  recovery draft. Destructive changes retain a library/session backup.
- Tightened name-click renaming to 250 ms, kept chevrons toggle-only, and added
  keyboard access to context menus, rename, and delete confirmation.

This is the library-management migration milestone. Complete settings/menu
parity, exports, release updates, and final performance checks remain pending.
The installed PyQt app is unchanged.

## 0.2.0 — December 2, 2026

- Added a separate filesystem library with explicit Save/Cmd+S, recovery drafts,
  external-change detection and Save/Discard/Cancel when closing.
- Preserved earlier Lab drafts when initializing the disk library for the first time.
- Added copy-import of the working MakeProject library, including configured
  template locations, binary files, custom tokens and Python settings.
- Details now follow each project's YAML metadata and retain values per project.
- Added custom text/Python token editing, interpreter selection and Python preamble.
- Added project generation from current edits with a native destination chooser.
  Existing output is preserved; overwrite and merge choices are a later milestone.
- Kept durable saves separate from cancellable previews; generation evaluates
  Python in a bounded child before publishing output.
- Added project includes, complete Python context and source navigation for
  included project errors; carried over the original preview builder.
- Added binary image/PDF display and kept performance demos separate from saved data.

This is the first functional migration milestone. Finder import, full library
management/refactoring, update installation and final performance validation are
still pending. The working PyQt release remains separate.

## 0.1.0 — December 2, 2026

- Integrated native Mac window buttons into the toolbar and removed the extra title row.
- Added repeatable packaged-app CPU, memory and disk-size comparisons with PyQt.
- Isolated native checks and benchmarks from saved prototype drafts.
- Separate Tauri/WebKit macOS prototype with the approved Quiet refinement UI.
- Shared browser and desktop frontend, five resizable dividers and guided trees.
- Monaco editing with template completions, keyboard navigation and retained undo.
- Real inline Python previews using a copied, supervised MakeProject engine.
- Persistent worker, stale-request cancellation and a two-second preview limit.
- System appearance, source-linked errors, SVG previews and sample creation dialogs.
- Restorable large-file, large-library and slow-Python exercises.
- Python process pipes in both modes; no Python network listener needed.

This release is an evaluation build, not a production migration.
