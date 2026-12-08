import type {TreeNode, Workspace} from './types';

const presentation = `# ---
# description: Presentation with inline Python in its file templates.
# fields:
#   - token: subtitle
#     label: Subtitle
#     placeholder: Optional
#   - token: venue
#     label: Venue
#     default: Conference
#   - token: talk_date
#     label: Talk date
#     placeholder: YYYY-MM-DD
#     default: 2026-12-31
# ---
- folder: "{mp:talk_date} {mp:venue}"
  contents:
    - figures: []
    - folder: preamble
      template: typst/preamble
    - file: "{mp:title}.typ"
      template: typst/presentation.typ
    - file_template: assets/project-mark.svg
`;

export const INITIAL_WORKSPACE: Workspace = {
    projects: {
        'Typst/Presentation.yaml': presentation,
        'Typst/Research proposal.yaml': `# Research proposal\n- folder: "{mp:title}"\n  contents:\n    - file: proposal.typ\n      template: typst/proposal.typ\n    - references: []\n`,
        'LaTeX/Article.yaml': `# LaTeX article\n- folder: "{mp:title}"\n  contents:\n    - file: main.tex\n      template: latex/article.tex\n    - figures: []\n`,
        'Notes.yaml': `# A simple notebook\n- folder: "{mp:title}"\n  contents:\n    - file: README.md\n      content: |\n        # {mp:title}\n        Created on {mp.py: __import__('datetime').date.today().isoformat()}\n    - notes: []\n`,
        'Try Python.yaml': `# Edit snippets in python-demo.txt below.\n# Try 2+3, then a date expression.\n- file: python-demo.txt\n  template: python-demo.txt\n`,
    },
    files: {
        'typst/presentation.typ': `// {mp:filename}
#import "preamble/base.typ": presentation

#show: presentation.with(
    title: [{mp:title}],
    subtitle: [{mp:subtitle}],
    venue: [{mp:venue}],
    date: [{mp.py: __import__('datetime').date.fromisoformat(context['talk_date']).strftime('%B %d, %Y')}],
)

= Geometry & topology

An inline Python example: *{mp.py: 2 + 3}*.

== A useful starting point

- Edit this template and watch the generated file.
- Try Cmd+D to select the next matching word.
- Use Cmd+F to find, or Ctrl+Space for suggestions.
`,
        'typst/preamble/base.typ': `// A minimal presentation layout
#let presentation(
    title: [],
    subtitle: [],
    venue: [],
    date: [],
    body,
) = {
    set page(paper: "presentation-16-9", margin: 24pt)
    set text(size: 20pt)
    align(center + horizon)[
        #text(size: 32pt, weight: "bold", title)
        #parbreak()
        #subtitle
        #parbreak()
        #venue · #date
    ]
    pagebreak()
    body
}
`,
        'typst/preamble/colors.typ': `#let project-colors = (
    ink: rgb("#292b30"),
    accent: rgb("#247b70"),
    paper: rgb("#f4f4f3"),
)
`,
        'typst/proposal.typ': `#set text(size: 11pt)
#align(center)[#text(size: 20pt, weight: "bold")[{mp:title}]]

= Overview

Describe the central question and why it matters.

= Approach

Outline the main ideas and expected outcomes.

// Generated in {mp.py: __import__('datetime').date.today().year}
`,
        'latex/article.tex': `\\documentclass{article}
\\usepackage{amsmath,amssymb}
\\title{{mp:title}}
\\author{{mp:author}}
\\date{\\today}

\\begin{document}
\\maketitle
\\section{Introduction}
An inline Python result: {mp.py: 2 + 3}.
\\end{document}
`,
        'assets/project-mark.svg': `<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240" viewBox="0 0 320 240">
  <rect width="320" height="240" rx="18" fill="#e8efec"/>
  <g fill="none" stroke="#247b70" stroke-width="3" stroke-linecap="round">
    <path d="M104 72h112v96H104z"/>
    <path d="M128 96h64M128 120h48M128 144h32"/>
    <path d="M80 96H64v96h112v-16"/>
  </g>
</svg>
`,
        'python-demo.txt': `Project: {mp:title}

Arithmetic: {mp.py: 2 + 3}
Uppercase: {mp.py: context['title'].upper()}
Today: {mp.py: __import__('datetime').date.today().isoformat()}

Try replacing 2 + 3 with another Python expression.
The generated preview updates without leaving this editor.
`,
        '.gitignore': `.DS_Store\n*.pdf\n`,
    },
    folders: ['typst', 'typst/preamble', 'latex', 'assets', '_Archive'],
};

export function buildTree(files: Record<string, string>, folders: string[] = [], hideExtension = false): TreeNode[] {
    const roots: TreeNode[] = [];
    const index = new Map<string, TreeNode>();
    const folder = (path: string): TreeNode => {
        if (index.has(path)) return index.get(path)!;
        const parts = path.split('/');
        const node: TreeNode = {name: parts.at(-1)!, path, kind: 'folder', children: []};
        index.set(path, node);
        if (parts.length > 1) folder(parts.slice(0, -1).join('/')).children!.push(node);
        else roots.push(node);
        return node;
    };
    for (const path of folders) if (path) folder(path);
    for (const [path, content] of Object.entries(files)) {
        const parts = path.split('/');
        const leaf = parts.at(-1)!;
        const node: TreeNode = {name: hideExtension ? leaf.replace(/\.ya?ml$/, '') : leaf, path, kind: 'file', content};
        if (parts.length > 1) folder(parts.slice(0, -1).join('/')).children!.push(node);
        else roots.push(node);
    }
    const sort = (nodes: TreeNode[]) => {
        nodes.sort((a, b) => Number(b.kind === 'folder') - Number(a.kind === 'folder') || a.name.localeCompare(b.name));
        for (const node of nodes) if (node.children) sort(node.children);
    };
    sort(roots);
    return roots;
}

export function flattenFiles(nodes: TreeNode[]): TreeNode[] {
    return nodes.flatMap(node => node.kind === 'file' ? [node] : flattenFiles(node.children || []));
}

export function languageFor(path: string) {
    const extension = path.split('.').at(-1)?.toLowerCase();
    return ({yaml: 'yaml', yml: 'yaml', typ: 'typst', tex: 'latex', py: 'python', md: 'markdown', json: 'json', svg: 'xml', html: 'html', css: 'css'} as Record<string, string>)[extension || ''] || 'plaintext';
}
