import assert from 'node:assert/strict';
import test from 'node:test';
import {templateSuggestions} from '../src/editorCompletions.ts';

const catalog = {
    files: ['typst/presentation.typ', 'typst/proposal.typ', 'latex/base.cls', 'A # title.typ'],
    folders: ['typst', 'latex'],
    projects: ['Typst/Presentation', 'Research proposal'],
    tokens: ['venue', 'talk_date'],
};

function apply(line, suggestion) {
    return line.slice(0, suggestion.startColumn - 1) + suggestion.insertText + line.slice(suggestion.endColumn - 1);
}

test('path completion replaces the entire partial value, including the suffix after the cursor', () => {
    const line = '    - file_template: typst/pr.typ';
    const column = line.indexOf('pr.typ') + 3;
    const item = templateSuggestions(line, column, catalog).find(item => item.label === 'typst/proposal.typ');
    assert.equal(apply(line, item), '    - file_template: typst/proposal.typ');
});

test('quoted reference remains quoted and preserves trailing YAML comments', () => {
    const line = '  template: "typst/pr.typ" # keep this comment';
    const column = line.indexOf('pr.typ') + 3;
    const item = templateSuggestions(line, column, catalog).find(item => item.label === 'typst/proposal.typ');
    assert.equal(apply(line, item), '  template: "typst/proposal.typ" # keep this comment');
});

test('unquoted reference preserves comments and quotes special filenames', () => {
    const line = 'template: pr # note';
    const item = templateSuggestions(line, 13, catalog).find(item => item.label === 'A # title.typ');
    assert.equal(apply(line, item), 'template: "A # title.typ" # note');
});

test('folder and project aliases choose the corresponding catalog', () => {
    assert.deepEqual(templateSuggestions('folder-template: ', 18, catalog).map(item => item.label), catalog.folders);
    assert.deepEqual(templateSuggestions('project_template: ', 19, catalog).map(item => item.label), catalog.projects);
    assert.equal(templateSuggestions('file-template: ', 16, catalog).some(item => item.kind === 'folder'), false);
    assert.equal(templateSuggestions('template: ', 11, catalog).some(item => item.kind === 'folder'), true);
});

test('a token completion replaces an existing closing brace exactly once', () => {
    const line = 'title: [{mp:ve}]';
    const column = line.indexOf('ve}') + 3;
    const item = templateSuggestions(line, column, catalog, 'typst').find(item => item.label === '{mp:venue}');
    assert.equal(apply(line, item), 'title: [{mp:venue}]');
});

test('keywords only appear in a YAML key position, not comments or text content', () => {
    const line = '    - file_temp';
    const items = templateSuggestions(line, line.length + 1, catalog);
    assert.equal(apply(line, items.find(item => item.label === 'file_template')), '    - file_template: ');
    assert.deepEqual(templateSuggestions('# template: ', 13, catalog), []);
    assert.deepEqual(templateSuggestions('title: hello', 13, catalog), []);
    assert.deepEqual(templateSuggestions('file_temp', 10, catalog, 'typst'), []);
});

test('completion does not rewrite a closed quote or a YAML comment', () => {
    const quoted = 'template: "typst/proposal.typ"';
    assert.deepEqual(templateSuggestions(quoted, quoted.length + 1, catalog), []);
    const comment = 'template: proposal # t';
    assert.deepEqual(templateSuggestions(comment, comment.length + 1, catalog), []);
});

test('completing an existing YAML key preserves its colon and value', () => {
    const line = '  file_template: typst/proposal.typ';
    const item = templateSuggestions(line, 7, catalog).find(item => item.label === 'file_template');
    assert.equal(apply(line, item), line);
});

test('filenames that YAML would interpret specially are quoted', () => {
    const files = ['*draft.typ', '&shared.typ', '!custom.typ', 'true', '42'];
    const line = 'template: ';
    const items = templateSuggestions(line, line.length + 1, {...catalog, files});
    for (const path of files) {
        assert.equal(apply(line, items.find(item => item.label === path)), `template: ${JSON.stringify(path)}`);
    }
});

test('single-quoted filenames with escaped apostrophes are replaced as one value', () => {
    const line = "template: 'old''name.typ' # keep comment";
    const item = templateSuggestions(line, 14, catalog).find(item => item.label === 'typst/proposal.typ');
    assert.equal(apply(line, item), "template: 'typst/proposal.typ' # keep comment");
});

test('double-quoted filenames with escaped quotes are replaced as one value', () => {
    const line = 'template: "old\\"name.typ" # keep comment';
    const item = templateSuggestions(line, 18, catalog).find(item => item.label === 'typst/proposal.typ');
    assert.equal(apply(line, item), 'template: "typst/proposal.typ" # keep comment');
});
