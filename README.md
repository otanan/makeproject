# MakeProject

MakeProject is a macOS desktop app for building project folders from YAML templates and reusable file templates. It is designed for fast iteration: define a structure once, then generate complete projects with tokens and content templates.

MakeProject 3 uses a Tauri desktop shell, a React/Monaco interface, and a bundled Python generation engine. The previous PyQt implementation remains in this repository for reference and migration verification.

## Features

- Project templates stored as YAML files
- File templates stored as real files you can edit with any text editor
- Guided folder trees with connecting lines, nested folders, file counts, and consistent icons
- **Folder templates** - insert entire groups of files with a single reference
- **Binary file support** - use images, PDFs, and other binary files as templates
- Token substitution across YAML and file templates
- Custom tokens managed in-app
- Optional Python blocks inside YAML for dynamic generation
- Python-backed custom tokens (same `{mp:token}` syntax)
- Preview tree before generation
- Conflict handling when generating into existing folders
- **Editor improvements** - syntax highlighting, local Find, VS Code-style line commands, and native text undo
- Context-aware autocomplete for YAML keywords, saved templates, and tokens
- Background previews and generation with cancellation
- **Keyboard shortcuts** - Cmd+Alt+Enter to generate, Cmd+P to search templates
- Automatic update checks, release notes before installing, and offline version history
- Quiet refinement interface with matching light/dark appearances and dialogs
- One movable library folder with first-run import of older template locations
- Searchable token library and a collapsible resource panel (Cmd+J)
- Roadmap: https://otanan.notion.site/makeproject

## Install (macOS)

Requires an Apple silicon Mac with macOS 11 or newer. Safari 14.1 or newer supplies the required system WebKit runtime; install available Safari updates on older macOS versions.

1. Download the latest `MakeProject.zip` from the [Releases page](https://github.com/otanan/makeproject/releases/latest).
2. Unzip and move `MakeProject.app` to `~/Applications` for automatic updates.
3. Launch the app. On first launch, choose the library to import; originals remain in place.

If the app is in a protected location, the updater will prompt you to move it to `~/Applications`.

## Updates and what's new

The update prompt shows your installed version, the available version, and the
release notes from that GitHub release before you choose **Update**. If a release
has no notes, the prompt says so; downloading and installing still works.

Open **Help → What's New** at any time to browse the scrolling history included
with your installed app. Releases are grouped under clear date headings, with
the installed version marked. Search for a feature, fix, version, or date, or
use the date shortcuts to jump through the history. **Cmd+F** focuses search;
**Escape** clears a search before closing the window. The window is resizable.
This works offline and includes the recorded changes from version 2.4.0 onward.
The same history is maintained in [CHANGELOG.md](CHANGELOG.md).

## Quick Start

1. Open the app.
2. In the Project Templates panel, create a new template.
3. Edit the YAML in the Project YAML panel.
4. Add or edit file templates in the File Templates panel.
5. Press **Cmd+Alt+Enter** to generate the project (or click Generate Project).

## Keyboard Shortcuts

| Shortcut (macOS) | Action |
| --- | --- |
| Cmd+Alt+Enter | Generate project from anywhere |
| Cmd+Enter / Cmd+Shift+Enter | Insert line below / above in an editor |
| Cmd+F | Find in the focused editor; otherwise search templates |
| Cmd+G / Cmd+Shift+G | Next / previous editor search match |
| Cmd+P | Search project templates |
| Cmd+N | New project template; preserve the previous draft |
| Cmd+J | Collapse or reopen File templates / Custom tokens |
| Cmd+S | Save the focused template or token |
| Cmd+Z / Cmd+Shift+Z | Undo / redo in the focused text field or editor |
| Ctrl+Space | Show suggestions in the focused editor |
| Tab / Shift+Tab | Indent / outdent the current line or selection |
| Cmd+] / Cmd+[ | Indent / outdent |
| Cmd+/ | Toggle line comments using the file's language |
| Option+Up / Option+Down | Move line or selection |
| Shift+Option+Up / Shift+Option+Down | Duplicate line or selection |
| Cmd+Shift+K | Delete line or selected lines |
| Cmd+L | Select line |
| Cmd++ / Cmd+- | Increase / decrease editor font size |

Find supports Enter/Shift+Enter, wraps at the document boundaries, and closes
with Escape. Cmd+Enter still generates when focus is outside a code editor.
These are common [VS Code macOS bindings](https://code.visualstudio.com/shortcuts/keyboard-shortcuts-macos.pdf),
including multi-cursor editing and regular-expression find/replace. Syntax highlighting is selected from the file template's name
and also appears in generated text previews.

## Autocomplete

Suggestions appear as you type. Use **Up/Down** to choose, **Tab** or **Enter**
to insert, and **Escape** to dismiss. **Ctrl+Space** or **Edit → Show Suggestions**
opens the list manually. Tab otherwise keeps its usual indentation behavior.
Once open, suggestions update in place with each keystroke, keeping the current
selection whenever it still matches instead of closing and reopening the popup.

- In Project YAML, typing `- fil` suggests keywords such as `file` and
  `file_template`, with short descriptions.
- After `file_template:` or a file's `template:`, suggestions list saved file
  templates. A template matching the preceding `file:` name ranks first;
  matching basenames and extensions follow. Type part of a filename or path
  to narrow the list.
- `folder_template:` and a folder's `template:` suggest template folders;
  `project_template:` suggests saved project templates.
- In YAML, file templates, and custom tokens, typing `{mp:` suggests built-in
  tokens, saved custom tokens, and project fields. Typing `{mp` also offers
  inline Python and Python block forms.

Inserted paths preserve existing quotes and comments and receive YAML quoting
when needed. Each accepted suggestion can be undone in one step. Suggestions
use cached library names and do not execute templates or Python snippets.
The popup leaves a gap below the current line, or opens above it when the screen
has more room there, so it does not cover what you are typing.

## Workspace and appearance

The Quiet refinement layout keeps the project library, both source editors,
Details, and generated previews visible together. Compact tabs switch between
file templates and custom tokens. **Generate project** is in the top toolbar;
save and generation feedback appears in the footer.

Drag the thin dividers to resize the main columns, the two source editor areas,
Details versus the generated preview, each resource tree versus its editor,
and the generated file tree versus its content preview. All six splitter
positions are remembered. The project sidebar can grow beyond 300 pixels.

Open **Settings… → Appearance** to choose **System**, **Light**, or
**Dark**. System follows macOS appearance changes while the app is open.
**View → Dark Mode** switches to an explicit light or dark appearance.
Settings and confirmation dialogs share the workspace's colors and controls.
Appearance and font changes preview immediately; Cancel restores the previous
settings. The Settings panel is resizable and remembers its size. Existing saved font sizes and panel
positions are preserved.

Errors and missing-template warnings above **Generated files** include an
underlined source location. Click it (or focus it and press Return) to open the
relevant file or project template and jump to the reported line. Hidden folders
are expanded and existing drafts are preserved.

## Project Templates (YAML)

Project templates are YAML files that describe the folder structure and file contents to generate.

### Explicit syntax

```yaml
- file: README.md
  content: |
    # {mp:title}

    {mp:description}

- folder: src
  contents:
    - file_template: main.py
    - folder: tests
```

### File template shorthand

`file_template` uses the same name for both the file and its template:

```yaml
- file_template: config.json  # Creates "config.json" using the "config.json" template
```

When the template is in a folder, only the basename is used:

```yaml
- file_template: python/main.py  # Creates "main.py" using the "python/main.py" template
```

### Folder templates

Use `folder_template` to insert all files from a template folder at once:

```yaml
- folder_template: boilerplate  # Inserts all files from the "boilerplate" folder
```

Or use the `template` property on a folder to populate it:

```yaml
- folder: src
  template: python-project  # Populates "src" with all files from "python-project" folder
```

This is equivalent to:

```yaml
- src:
  - folder_template: python-project
```

### Implicit folder syntax

```yaml
- "Teaching - {mp:title}":
  - Quizzes.md
  - file: lesson-plan.md
    content: |
      # Lesson Plan
      {mp:description}
  - folder: resources
```

### Include another project template

```yaml
- project_template: base-web-app
  title: {mp:title} API
  description: Backend portion of {mp:title}.
```

You can override `title` and `description` when including another project template.

### Python-driven items

```yaml
- python: |
    result = [
      {"file": f"Quiz {i}.tex", "content": f"\\\\section*{{Quiz {i}}}\\n"}
      for i in range(3)
    ]
```

Notes:
- Tokens are case-insensitive: `{mp:title}` and `{MP:Title}` are equivalent.
- For tokenized folder names in implicit syntax, use quotes: `"{mp:title}"`.
- The Python block must return or print a list of items in the same format as the YAML list.

## File Templates

File templates are real files stored on disk. You can edit them in any text editor.

Both template libraries display folders as a guided tree. Connecting lines end
at each folder's last visible child, and filenames align consistently with their
depth. Folder counts include all descendant templates, even when collapsed or
filtered. Search reveals matching files with their parent folders. Left/Right
arrows collapse, expand, or navigate the hierarchy; empty folders stay visible.
The generated-project preview uses the same icons, spacing, and branch guides.
Guides continue through expanded subfolders to the next sibling and gain contrast
on selected rows and drag targets in either theme.
Opening an empty folder reveals an **Empty folder** child row. Folder toggles
reuse existing rows, while still detecting files added or removed in Finder.

Click anywhere on a folder row to expand or collapse it. Right-click a folder and
choose **Rename**, or double-click its name/icon within 250 ms (or your system's
double-click interval if faster). Slower pairs of clicks toggle normally;
double-clicking the disclosure arrow, guide gutter, or count only toggles.
Choose **New Folder** from a folder's context menu to create a subfolder,
or right-click empty list space to
create one at the root. Drag files or folders between folders in either library;
drop on empty list space to move them back to the root. During a drag, a shared
tint marks the destination's direct file peers and a footer names the destination.
Empty folders highlight their folder header; the New Template and New Folder
buttons stay neutral and do not accept drops. Folder moves preserve
unsaved drafts and the entire nested structure. Existing names are never replaced.
New names receive keyboard focus with the suggested text selected. **Duplicate**
opens the copy's name for editing; Escape keeps its automatically numbered name.

Renaming or moving a file template, template folder, or project template updates
literal YAML references across the project library, including open documents and
unsaved drafts. Comments, quoting, output filenames, and unrelated file contents
are preserved. Folder moves update references to every descendant path. If a
reference cannot be safely rewritten, the operation stops with an explanation;
failed writes restore the original references. Paths computed by Python or
tokens remain unchanged because they cannot be resolved statically.

Drop files or folders from Finder into **File Templates** to copy them into the
library. Drop on a folder to import there, on a file to use its parent folder, or
on empty space to import at the root. Copies run in the background, leave the
originals untouched, and use numbered names when a name already exists. Folder
imports preserve nested and empty folders, hidden files, and permissions;
symbolic links inside dropped folders are reported as unsupported.

Select an SVG, image, or PDF to see a visual preview in the file template pane or
generated-project preview. Use **Fit**, **+**, and **−** to adjust the view, and
the page controls to navigate PDFs. These previews are read-only; text templates
continue to open in the code editor. Animated images show their first frame.

Default location:

```
~/Library/Application Support/MakeProject/file_templates
```

Each file template can be referenced by path in YAML. For example, if you have:

```
file_templates/
  main.py
  logo.png
  teaching/
    quiz.tex
    handout.pdf
```

Use them like this:

```yaml
- file: main.py
  template: main.py
- file: quiz_01.tex
  template: teaching/quiz.tex
- file_template: logo.png  # Binary files are copied as-is
- file_template: teaching/handout.pdf
```

### Binary files

Binary files (images, PDFs, documents, etc.) are automatically detected by extension and copied without token substitution:

**Supported binary formats:**
- Images: `.png`, `.jpg`, `.jpeg`, `.gif`, `.bmp`, `.ico`, `.svg`
- Documents: `.pdf`, `.doc`, `.docx`, `.xls`, `.xlsx`, `.ppt`, `.pptx`
- Archives: `.zip`, `.tar`, `.gz`, `.bz2`, `.7z`, `.rar`
- Media: `.mp3`, `.mp4`, `.avi`, `.mov`, `.wav`, `.flac`
- Fonts: `.ttf`, `.otf`, `.woff`, `.woff2`
- Databases: `.db`, `.sqlite`, `.sqlite3`

Text files support token substitution:

```python
#!/usr/bin/env python3
"""
{mp:title} - {mp:description}
"""

def main():
    print("Hello from {mp:title}!")

if __name__ == "__main__":
    main()
```

### Organizing with folders

Organize file templates into folders for better organization:

```
file_templates/
  web/
    index.html
    style.css
    script.js
  python/
    main.py
    requirements.txt
    __init__.py
```

Right-click a folder and select **"Generate this folder"** to generate all templates in that folder to a chosen directory.

## Tokens

Tokens are written as `{mp:name}` and replaced during generation.

Built-in tokens:

- `title` (Project title)
- `description` (Project description)

Context dict keys (available in Python tokens as `context["key"]`):

- `title`, `description` (built-in)
- Custom tokens by name (case-insensitive)
- File-scoped keys for file content and file templates only: `filename` (e.g. `foo.txt`), `file_stem` (e.g. `foo`), `file_ext` (e.g. `.txt`)

All keys are added with lowercase aliases for case-insensitive lookups.

Custom tokens:

Use the Custom Tokens panel to add your own (for example, `email`), then reference them with `{mp:email}`.
Custom tokens can also be marked as Python; the app evaluates them when referenced with `{mp:name}` (same syntax as text tokens).
Single-line Python values are treated as expressions, multi-line values are treated as blocks.

Python tokens work in both inline YAML content and file templates.

Whitespace inside the token delimiters is allowed: `{ mp.py: 2+3 }` and
`{mp.py: 2+3}` both render as `5`. The same applies to ordinary tokens such as
`{ mp:title }` and block delimiters `{ mp.py } ... { /mp.py }`.

Use `{mp.py: expression}` for a single expression, or `{mp.py} ... {/mp.py}` for a code block. Expressions can contain dictionaries, nested braces, and f-strings. Multi-line
snippets can assign `result`, print a value, return a value, or end with an
expression. For example, this works inside a `.tex`, `.py`, or other text file template:

```text
{mp.py: f"{context['file_stem']} — {context['title']}"}

{mp.py}
rows = [f"{i},{i*i}" for i in range(4)]
"\n".join(rows)
{/mp.py}
```

Python runs during preview as well as generation. The default interpreter runs
in-process and has no execution timeout. Cancel and closing the app prevent
subsequent generation writes; they do not forcibly interrupt Python already
running in that process.

## Python Settings

The Settings window includes a Python tab:

- Python interpreter path (defaults to the app's Python interpreter). A custom executable, including a virtual environment, runs snippets in a subprocess with a 10-second timeout.
- Python Preamble: code that runs before every Python expression or block during generation, so you can define helpers or shared variables.

## Generating Projects

1. Press **Cmd+Alt+Enter** (or click Generate Project).
2. Choose an output folder.
3. Resolve conflicts when prompted:
   - **Overwrite**, **Merge**, **Keep Both**, **Skip**, or **Cancel** depending on the conflict.
   - Check **"Apply to all"** to use the same decision for all remaining conflicts.

Preview computation and generation run in the background. Typing keeps the
latest pending preview instead of queueing every intermediate edit. Generation
shows progress and a Cancel button. Existing files are replaced atomically;
cancelling preserves already completed files, and does not roll back the whole
project. Folder and file conflict choices have separate "Apply to all" scopes.

Generation captures the current YAML, title, and custom-field values when you
start it. Referenced template files, saved custom tokens, and Python settings are
read during rendering, so finish saving those before starting generation.

## Library location and upgrading

MakeProject 3 keeps project templates, file templates (including binary assets), custom tokens, Python settings, recovery drafts, and backups in one library. The default root is:

```text
~/Library/Application Support/MakeProject Library
```

Use **Settings → Library** to move the library or open an existing one. Its current location is shown there. Do not rename internal metadata files or combine two libraries by copying their metadata over one another.

When no new-format production library exists, the first-run screen detects older MakeProject and Lab libraries. It shows the source folders and template counts before copying. Choose **MakeProject Lab** if that is where you have been doing your latest work; choose the older MakeProject library otherwise. The import includes configured custom template paths, custom tokens, Python preferences, and supported appearance/editor settings. Older single-YAML file-template collections are supported too. Originals are kept in place, and migration provenance and original preferences are archived in the destination for recovery. Missing or unreadable sources stop the import with an actionable error.

Existing production libraries reopen directly. Import is not a continuing sync: changes made afterward in PyQt or Lab do not alter the production library. Keep those apps and source folders until you have verified your templates and generated output. Opaque Qt window geometry cannot be reused by Tauri; the new workspace starts with its own layout.

## Examples

### Example 1: Simple Python Project

**Project Template (simple-python):**
```yaml
- file: README.md
  content: |
    # {mp:title}

    {mp:description}

    ## Installation

    ```bash
    pip install -r requirements.txt
    ```

- file_template: main.py
- file_template: requirements.txt
- folder: tests
  contents:
    - file: __init__.py
    - file: test_main.py
      content: |
        import pytest
        from main import main

        def test_main():
            assert main() is not None
```

**File Template (main.py):**
```python
#!/usr/bin/env python3
"""
{mp:title}

{mp:description}

Author: {mp:email}
"""

def main():
    """Main entry point."""
    print("Hello from {mp:title}!")
    return 0

if __name__ == "__main__":
    main()
```

**File Template (requirements.txt):**
```
pytest>=7.0.0
```

**Custom Token:**
- `email` = "yourname@example.com"

**Result:** Press Cmd+Alt+Enter, choose output folder, and get a complete Python project with tests!

### Example 2: Web Project with Assets

**File Templates (web folder):**
```
file_templates/
  web/
    index.html
    style.css
    script.js
  assets/
    logo.png
    favicon.ico
```

**Project Template:**
```yaml
- file_template: web/index.html
- file_template: web/style.css
- file_template: web/script.js
- folder: assets
  template: assets  # Populates with logo.png and favicon.ico
```

**File Template (web/index.html):**
```html
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{mp:title}</title>
    <link rel="stylesheet" href="style.css">
    <link rel="icon" href="assets/favicon.ico">
</head>
<body>
    <header>
        <img src="assets/logo.png" alt="{mp:title} Logo">
        <h1>{mp:title}</h1>
    </header>
    <main>
        <p>{mp:description}</p>
    </main>
    <script src="script.js"></script>
</body>
</html>
```

The binary files (logo.png, favicon.ico) are copied as-is without token processing.

### Example 3: Teaching Materials with Python

**Project Template (course-module):**
```yaml
- folder: "{mp:title}"
  contents:
    - file: syllabus.md
      content: |
        # {mp:title}

        {mp:description}

        ## Instructor
        {mp:instructor}

        ## Schedule
        {mp.py:
          weeks = int(context.get("weeks", 12))
          "\n".join([f"- Week {i}: TBD" for i in range(1, weeks + 1)])
        }

    - python: |
        num_quizzes = int(context.get("num_quizzes", 3))
        result = [
          {"file": f"quiz-{i:02d}.tex", "template": "teaching/quiz.tex"}
          for i in range(1, num_quizzes + 1)
        ]

    - folder: handouts
      template: teaching/handouts

    - folder: solutions
```

**File Template (teaching/quiz.tex):**
```latex
\documentclass{article}
\usepackage[utf8]{inputenc}

\title{{mp:title} - Quiz}
\author{{mp:instructor}}
\date{\today}

\begin{document}

\maketitle

\section*{Instructions}
Answer all questions. Show your work.

% Questions go here

\end{document}
```

**Custom Tokens:**
- `instructor` = "Dr. Smith"
- `weeks` = "12"
- `num_quizzes` = "5"

**Result:** Generates a complete course module with syllabus, multiple quiz files, handouts folder populated from templates, and solutions folder.

### Example 4: Multi-Repository Setup

**Project Template (fullstack-app):**
```yaml
- folder: backend
  contents:
    - project_template: python-api
      title: {mp:title} API
      description: Backend for {mp:title}

- folder: frontend
  contents:
    - project_template: react-app
      title: {mp:title} UI
      description: Frontend for {mp:title}

- folder: shared
  contents:
    - folder_template: config  # Shared config files

- file: docker-compose.yml
  content: |
    version: '3.8'
    services:
      backend:
        build: ./backend
        ports:
          - "8000:8000"
      frontend:
        build: ./frontend
        ports:
          - "3000:3000"

- file: README.md
  content: |
    # {mp:title}

    {mp:description}

    ## Getting Started

    ```bash
    docker-compose up
    ```
```

This creates a complete full-stack application with separate backend and frontend folders, each populated from their own project templates, plus shared configuration and Docker setup.

### Example 5: Report with LaTeX and Data

**Project Template (research-report):**
```yaml
- folder: "{mp:title}-report"
  contents:
    - file_template: latex/report.tex
    - file_template: latex/references.bib

    - folder: figures
      contents:
        - file_template: figures/graph.png
        - file_template: figures/diagram.pdf

    - folder: data
      contents:
        - file: dataset.csv
          content: |
            {mp.py:
              import random
              rows = ["x,y"]
              for i in range(10):
                  x = i
                  y = random.randint(0, 100)
                  rows.append(f"{x},{y}")
              "\n".join(rows)
            }

    - file: Makefile
      content: |
        report.pdf: report.tex references.bib
        	pdflatex report.tex
        	bibtex report
        	pdflatex report.tex
        	pdflatex report.tex

        clean:
        	rm -f *.aux *.log *.bbl *.blg *.out
```

This generates a complete LaTeX report with figures (binary files copied as-is), dynamically generated data, and a Makefile for compilation.

## Tips

- **Search templates** - Use Cmd+P for project templates, or either library search field
- **Organize with folders** - Group related file templates into folders and use `folder_template` or the `template` property to insert them all at once
- **Binary files** - Add logos, PDFs, or other assets to file templates; they'll be copied without modification
- **Preview before generating** - Use the Preview panel to see exactly what will be created
- **Generate single files** - Right-click a file template and select "Generate this file" to create it standalone
- **Generate entire folders** - Right-click a folder in File Templates and select "Generate this folder" to create all files in that folder
- **Apply to all conflicts** - When generating into an existing folder, check "Apply to all" to handle all conflicts the same way
- **Python for dynamic content** - Use Python blocks to generate repetitive structures or computed content
- **Case-insensitive tokens** - `{mp:title}`, `{MP:TITLE}`, and `{Mp:Title}` all work the same

## Development and verification

The production app lives in [`desktop/`](desktop/). See [desktop/README.md](desktop/README.md) for build requirements, isolated test commands, packaging, and the migration/release checklist. The root `makeproject/` Python package and `main.py` retain the legacy PyQt implementation for comparison; they are not the production entry point.

```sh
make install                 # Install frontend dependencies
make run                     # Run the native Tauri app in development
make test                    # Backend regression tests
make test-browser            # Browser tests against an isolated running test server
make build                   # Build a local app; never installs or publishes
make changelog-check
make release-notes
```

Use `MAKEPROJECT_LIBRARY_DIR` to isolate the Tauri library. The historical `MAKEPROJECT_LAB_DATA_DIR` alias remains supported by test harnesses. Do not use `MAKEPROJECT_DATA_DIR` for the Tauri shell: the legacy generation engine uses that name internally for temporary render data. Browser previews use a separate **MakeProject Browser** library. First-run legacy discovery is enabled by the production native host; tests enable it explicitly only with fixture paths.

The previous Python regression suite remains available via `make test-legacy`; `make run-legacy` launches the original GUI. Review artifacts, test reports, and local build packages belong in `_AI/`.

### Release notes and updates

Keep versions aligned in `desktop/package.json`, its lockfile, `desktop/src-tauri/Cargo.toml`, its lockfile, `desktop/src-tauri/tauri.conf.json`, and `desktop/src/releases.ts`. Add a dated entry to `CHANGELOG.md`; `make release-notes` extracts the current production entry. The frozen PyQt package version remains 2.7.7.

The release pipeline produces exactly one ZIP, **MakeProject.zip**, for the legacy updater, plus the signed **MakeProject.app.tar.gz** and **latest.json** manifest for Tauri. Older deployed versions select the first ZIP asset, so do not add another ZIP to the release. Public updater signing keys belong in source; private signing keys must stay outside the repository and have a separate secure backup. See [desktop/RELEASING.md](desktop/RELEASING.md) before publishing.

## Contributing

Issues and feature requests: https://github.com/otanan/makeproject/issues
