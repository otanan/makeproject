import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {stripTypeScriptTypes} from 'node:module';
import test from 'node:test';

const source = stripTypeScriptTypes(readFileSync(new URL('../src/fileImportTargets.ts', import.meta.url), 'utf8'), {mode: 'transform'});
const {libraryDropTarget} = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);

function hit({collection = 'files', path, kind = 'file', control = false} = {}) {
    const root = collection ? {dataset: {libraryRoot: collection}, contains: () => true} : null;
    const row = path === undefined ? null : {dataset: {path, kind}};
    return {
        closest(selector) {
            if (selector === '[data-library-root]') return root;
            if (selector === '[data-path][data-kind]') return row;
            return control ? {} : null;
        },
    };
}

test('native folder, file and root drops resolve to the actual destination folder', () => {
    let element = hit({path: 'typst/preamble', kind: 'folder'});
    globalThis.document = {elementFromPoint: () => element};
    try {
        assert.deepEqual(libraryDropTarget(400, 200, 1), {collection: 'files', targetFolder: 'typst/preamble'});
        element = hit({path: 'typst/preamble/base.typ'});
        assert.deepEqual(libraryDropTarget(400, 200, 1), {collection: 'files', targetFolder: 'typst/preamble'});
        element = hit({path: 'readme.md'});
        assert.deepEqual(libraryDropTarget(400, 200, 1), {collection: 'files', targetFolder: ''});
        element = hit({collection: 'projects'});
        assert.deepEqual(libraryDropTarget(400, 200, 1), {collection: 'projects', targetFolder: ''});
        element = hit({path: 'empty/:empty'});
        assert.deepEqual(libraryDropTarget(400, 200, 1), {collection: 'files', targetFolder: 'empty'});
    } finally {delete globalThis.document;}
});

test('controls, inert panels and nonlibrary content never receive native imports', () => {
    let element;
    globalThis.document = {elementFromPoint: () => element};
    try {
        for (element of [null, hit({control: true}), hit({collection: null}), hit({collection: 'generated'})]) {
            assert.deepEqual(libraryDropTarget(100, 200, 1), {collection: null, targetFolder: null});
        }
    } finally {delete globalThis.document;}
});

test('logical AppKit points and physical pixel coordinates hit the same CSS row', () => {
    const positions = [];
    globalThis.document = {elementFromPoint(x, y) {positions.push([x, y]); return hit({path: 'target', kind: 'folder'});}};
    try {
        libraryDropTarget(400, 240, 1);
        libraryDropTarget(800, 480, 2);
        assert.deepEqual(positions, [[400, 240], [400, 240]]);
    } finally {delete globalThis.document;}
});
