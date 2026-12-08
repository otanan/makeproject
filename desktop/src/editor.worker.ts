// Workers have a separate global scope, so install the API needed by Monaco's
// Unicode highlighter here as well as in the main application.
import 'core-js/actual/object/has-own';
import 'monaco-editor/editor/editor.worker';
