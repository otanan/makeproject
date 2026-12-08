import type {languages} from 'monaco-editor/editor/editor.api';

type Rule = languages.IMonarchLanguageRule;

/**
 * Monaco's native embedded-language support keeps literal file content in its
 * own tokenizer. The filename must precede `content` in the same YAML mapping;
 * unrecognized filenames and ordinary YAML scalars stay plain text.
 *
 * State parameters carry the language and indentation, never document offsets.
 * Monaco can therefore retokenize from an edited line without replacing models
 * or maintaining a second parser alongside the editor.
 */
export function projectYamlTokenizer(yaml: Rule[]): Record<string, Rule[]> {
    const files: Rule[] = [];
    for (const [language, extensions] of [
        ['typst', 'typ'], ['python', 'py'], ['latex', '(?:tex|sty|cls)'],
        ['markdown', 'md'], ['yaml', '(?:yaml|yml)'],
    ]) {
        // Monarch takes regex flags from the language, so case-fold only suffixes.
        const suffix = extensions.replace(/[a-z]/g, letter => `[${letter}${letter.toUpperCase()}]`);
        const filename = `(?:"[^"\\n]*\\.${suffix}"|'[^'\\n]*\\.${suffix}'|[^#'"\\n]*\\.${suffix})[ \\t]*(?:#.*)?$`;
        // Replace the list marker with one space to obtain the mapping indent.
        files.push([
            new RegExp(`^( *)(-)( +)(?=file[ \\t]*:[ \\t]*${filename})`),
            ['', 'delimiter', {token: '', next: `@file.${language}.$1 $3`}],
        ]);
        files.push([
            new RegExp(`^( *)(?=file[ \\t]*:[ \\t]*${filename})`),
            {token: '', next: `@file.${language}.$1`},
        ]);
    }

    const content: Rule[] = [];
    // Explicit YAML indentation indicators are relative to the mapping key.
    for (let indent = 1; indent <= 9; indent++) {
        content.push([
            new RegExp(`^($S3)(content)([ \\t]*:[ \\t]*)(\\|(?:${indent}[+-]?|[+-]${indent}))(?=[ \\t]*(?:#.*)?$)`),
            ['', 'keyword', 'delimiter', {token: 'delimiter', next: `@explicitStart.$S2.$S3${' '.repeat(indent)}`}],
        ]);
    }
    content.push([
        /^($S3)(content)([ \t]*:[ \t]*)(\|[+-]?)(?=[ \t]*(?:#.*)?$)/,
        ['', 'keyword', 'delimiter', {token: 'delimiter', next: '@blockStart.$S2.$S3'}],
    ]);

    const scalars: Rule[] = [];
    const key = '(?:[\\w-]+|"[^"\\n]+"|\'[^\'\\n]+\')';
    for (let indent = 0; indent <= 9; indent++) {
        const marker = indent ? `[|>](?:${indent}[+-]?|[+-]${indent})` : '[|>][+-]?';
        const state = indent ? 'explicitStart' : 'blockStart';
        const extra = ' '.repeat(indent);
        scalars.push([
            new RegExp(`^( *)(-)( +)(${key})([ \\t]*:[ \\t]*)(${marker})(?=[ \\t]*(?:#.*)?$)`),
            ['', 'delimiter', '', 'keyword', 'delimiter', {token: 'delimiter', next: `@${state}.plaintext.$1 $3${extra}`}],
        ]);
        scalars.push([
            new RegExp(`^( *)(${key})([ \\t]*:[ \\t]*)(${marker})(?=[ \\t]*(?:#.*)?$)`),
            ['', 'keyword', 'delimiter', {token: 'delimiter', next: `@${state}.plaintext.$1${extra}`}],
        ]);
    }

    return {
        root: [...files, ...scalars, ...yaml],
        file: [
            ...content,
            // A new sibling or a parent mapping ends this file's scope.
            [/^(?!$S3)(?= *\S)/, {token: '@rematch', next: '@pop'}],
            // A nested file can establish its own language, then return here.
            ...files.filter((_, index) => index % 2 === 0),
            ...scalars,
            ...yaml,
        ],
        blockStart: [
            // The first nonblank line establishes the block's indentation.
            [/^($S3 +)(?=\S)/, {token: '@rematch', switchTo: '@blockBody.$S2.$1', nextEmbedded: '$S2'}],
            [/^(?= *\S)/, {token: '@rematch', next: '@pop'}],
            ...yaml,
        ],
        explicitStart: [
            [/^($S3)(?= *\S)/, {token: '@rematch', switchTo: '@blockBody.$S2.$S3', nextEmbedded: '$S2'}],
            [/^(?= *\S)/, {token: '@rematch', next: '@pop'}],
            ...yaml,
        ],
        blockBody: [
            // Blank lines do not end a scalar; deeper code indentation is valid.
            [/^(?!$S3)(?= *\S)/, {token: '@rematch', next: '@pop', nextEmbedded: '@pop'}],
        ],
    };
}
