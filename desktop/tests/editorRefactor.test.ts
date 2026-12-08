import assert from 'node:assert/strict';
import test from 'node:test';
import {mapTextOffset, textChanges} from '../src/editorRefactor.ts';

function apply(before: string, after: string) {
    const edits = textChanges(before, after);
    return edits.reduceRight((text, edit) => text.slice(0, edit.start) + edit.text + text.slice(edit.end), before);
}

test('reference edits preserve surrounding text and map the caret after a longer path', () => {
    const before = '# Notes\n- template: old/report.typ # keep comment\n- template: old/base.typ\n';
    const after = '# Notes\n- template: archive/new/report.typ # keep comment\n- template: archive/new/base.typ\n';
    const changes = textChanges(before, after);
    assert.equal(changes.length, 2);
    assert.equal(apply(before, after), after);
    assert.equal(mapTextOffset(before.indexOf('# keep'), changes), after.indexOf('# keep'));
    assert.equal(mapTextOffset(before.indexOf('Notes'), changes), before.indexOf('Notes'));
    assert.equal(mapTextOffset(before.length, changes), after.length);
});

test('Unicode file names and CRLF keep UTF-16 offsets and character boundaries intact', () => {
    const before = '# 😀\r\n- template: 😀/base.typ\r\n';
    const after = '# 😀\r\n- template: 😁-new/base.typ\r\n';
    const edits = textChanges(before, after);
    assert.equal(apply(before, after), after);
    assert.equal(edits[0].start, before.lastIndexOf('😀'));
    assert.equal(mapTextOffset(before.indexOf('/base'), edits), after.indexOf('/base'));
});

test('sparse changes in a large file do not replace unchanged lines', () => {
    const before = Array.from({length: 20000}, (_, index) => index % 5000 ? `# comment ${index}` : '- template: old.typ').join('\n');
    const after = before.replaceAll('old.typ', 'new-folder/new.typ');
    const edits = textChanges(before, after);
    assert.equal(edits.length, 4);
    assert.ok(edits.every(edit => !edit.text.includes('\n')));
    assert.equal(apply(before, after), after);
});

test('line-count changes and empty text still produce correct edits', () => {
    for (const [before, after] of [['', 'hello'], ['hello', ''], ['one\ntwo\nthree', 'one\ninserted\ntwo\nthree'], ['same', 'same']]) {
        assert.equal(apply(before, after), after);
    }
});
