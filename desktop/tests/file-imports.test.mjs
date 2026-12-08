import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {stripTypeScriptTypes} from 'node:module';
import test from 'node:test';

const source = stripTypeScriptTypes(readFileSync(new URL('../src/fileImportEntries.ts', import.meta.url), 'utf8'), {mode: 'transform'});
const {readSelectedFiles, readDroppedEntries} = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
const entry = (name, bytes) => ({
    name, isFile: true, isDirectory: false,
    file(resolve) {resolve(new File([bytes], name));},
});
const directory = (name, batches) => ({
    name, isFile: false, isDirectory: true,
    createReader() {
        let position = 0;
        return {readEntries(resolve) {setTimeout(() => resolve(batches[position++] || []), 0);}};
    },
});
const drop = entries => ({items: entries.map(value => ({kind: 'file', webkitGetAsEntry: () => value, getAsFile: () => null})), files: []});

test('browser uploads retain exact binary bytes and nested relative file paths', async () => {
    const image = new File([new Uint8Array([0, 255, 128, 10])], 'sample.png');
    Object.defineProperty(image, 'webkitRelativePath', {value: 'illustrations/sample.png'});
    const text = new File(['αβ\n# Heading'], 'notes.typ');
    const result = await readSelectedFiles([image, text]);
    assert.equal(result[0].path, 'illustrations/sample.png');
    assert.deepEqual([...Buffer.from(result[0].data, 'base64')], [0, 255, 128, 10]);
    assert.equal(Buffer.from(result[1].data, 'base64').toString('utf8'), 'αβ\n# Heading');
});

test('directory drops retain empty folders, dotfiles and entries beyond the first batch', async () => {
    const hundred = Array.from({length: 100}, (_, index) => entry(`${index}.txt`, String(index)));
    const result = await readDroppedEntries(drop([directory('bundle', [
        hundred,
        [entry('.hidden', 'hidden'), directory('empty', [[]]), directory('nested', [[entry('last.typ', 'last')]])],
        [],
    ])]));
    assert.equal(result.filter(item => item.kind === 'file').length, 102);
    assert.deepEqual(result.find(item => item.path === 'bundle/empty'), {path: 'bundle/empty', kind: 'folder'});
    assert.equal(Buffer.from(result.find(item => item.path === 'bundle/nested/last.typ').data, 'base64').toString(), 'last');
    assert.ok(result.find(item => item.path === 'bundle/.hidden'));
});

test('drop handles are captured before the browser protects DataTransfer', async () => {
    let protectedMode = false;
    const value = directory('folder', [[entry('a.txt', 'a')], []]);
    const transfer = {
        get files() {assert.equal(protectedMode, false); return [];},
        items: [{kind: 'file', webkitGetAsEntry() {assert.equal(protectedMode, false); return value;}, getAsFile() {assert.equal(protectedMode, false); return null;}}],
    };
    const pending = readDroppedEntries(transfer);
    protectedMode = true;
    assert.equal((await pending).length, 2);
});

test('failed directory reads reject the whole import instead of returning a partial tree', async () => {
    const failed = {name: 'unreadable', isDirectory: true, isFile: false, createReader() {return {readEntries(_resolve, reject) {reject(new Error('Permission denied'));}};}};
    await assert.rejects(readDroppedEntries(drop([entry('good.txt', 'good'), failed])), /Permission denied/);
});

test('oversized browser imports fail before reading large files into memory', async () => {
    let read = false;
    const tooLarge = {name: 'huge.pdf', size: 9 * 1024 * 1024, async arrayBuffer() {read = true; return new ArrayBuffer(0);}};
    await assert.rejects(readSelectedFiles([tooLarge]), /8 MB/);
    assert.equal(read, false);
});
