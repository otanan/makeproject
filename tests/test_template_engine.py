import io
import sys
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from makeproject import library
from makeproject.template_engine import (
    FileNode,
    TokenContext,
    YAMLParseError,
    build_file_tree,
    generate_project,
    get_file_template_content,
    parse_yaml,
    substitute_tokens,
)


class PythonSnippetTests(unittest.TestCase):
    def setUp(self):
        self.preamble = patch.object(library, "get_python_preamble", return_value="")
        self.preamble.start()
        self.addCleanup(self.preamble.stop)
        self.context = TokenContext(title="Demo")
        interpreter = patch.object(library, "get_python_interpreter_path", return_value=Path(sys.executable))
        interpreter.start()
        self.addCleanup(interpreter.stop)

    def test_expressions_containing_braces(self):
        cases = {
            '{mp.py: {"answer": 42}["answer"]}': "42",
            '{mp.py: f"{context[\'title\']}!"}': "Demo!",
            '{mp.py: "a}b"}': "a}b",
            '{mp.py: """a}b"""}': "a}b",
            '{mp.py: {n for n in range(3)} == {0, 1, 2}}': "True",
            '{MP.PY: {"a": {"b": 3}}["a"]["b"]}': "3",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(substitute_tokens(source, self.context), expected)

    def test_multiple_snippets_keep_surrounding_text(self):
        source = 'A{mp.py: {"x": 2}["x"]}B{mp.py: 3}C'
        self.assertEqual(substitute_tokens(source, self.context), "A2B3C")

    def test_python_tokens_accept_whitespace_after_opening_brace(self):
        for source in (
            "{ mp.py: 2+3 }",
            "{\tmp.py:\t2+3\t}",
            '{ MP.PY : {"value": 2}["value"]+3 }',
            "{\n mp.py:\n    2+3\n}",
        ):
            with self.subTest(source=source):
                self.assertEqual(substitute_tokens(source, self.context), "5")

    def test_spaced_python_block_delimiters(self):
        source = '{ mp.py }\nvalue = {"answer": 5}\nvalue["answer"]\n{ /MP.PY }'
        self.assertEqual(substitute_tokens(source, self.context), "5")

    def test_spaced_tokens_mix_with_compact_tokens(self):
        source = "title: [{mp:title}], date: [{ mp.py: 2+3 }], author: [{ MP:title }],"
        self.assertEqual(substitute_tokens(source, self.context),
                         "title: [Demo], date: [5], author: [Demo],")

    def test_spaced_python_error_is_reported_instead_of_left_literal(self):
        with self.assertRaises(YAMLParseError) as caught:
            substitute_tokens("Heading\n{ mp.py: 1 / 0 }", self.context)
        self.assertEqual(caught.exception.line, 2)
        with self.assertRaisesRegex(YAMLParseError, "[Uu]nclosed"):
            substitute_tokens("{ mp.py: 2+3", self.context)

    def test_adjacent_latex_braces_are_preserved(self):
        source = r'''\title{{mp.py: f"{context['title']}"}}'''
        self.assertEqual(substitute_tokens(source, self.context), r'\title{Demo}')

    def test_multiline_inline_snippet_uses_final_expression(self):
        source = '{mp.py:\n    rows = [f"{i},{i*i}" for i in range(3)]\n    "\\n".join(rows)\n}'
        self.assertEqual(substitute_tokens(source, self.context), "0,0\n1,1\n2,4")

    def test_braces_in_python_comments_do_not_close_token(self):
        source = '{mp.py:\n    # Ignore this }\n    result = "yes"\n}'
        self.assertEqual(substitute_tokens(source, self.context), "yes")

    def test_blocks_support_result_print_return_and_final_expression(self):
        for code in ['result = "yes"', 'print("yes")', 'return "yes"', 'value = "yes"\nvalue']:
            with self.subTest(code=code):
                source = "{mp.py}\n" + code + "\n{/mp.py}"
                self.assertEqual(substitute_tokens(source, self.context), "yes")

    def test_print_does_not_replace_process_stdout(self):
        stdout = sys.stdout
        self.assertEqual(substitute_tokens('{mp.py: print("hello")}', self.context), "hello")
        self.assertIs(sys.stdout, stdout)

    def test_concurrent_print_capture_is_isolated(self):
        def render(index):
            return substitute_tokens(
                '{mp.py}\nimport time\nprint(context["title"])\ntime.sleep(0.005)\nprint(context["title"])\n{/mp.py}',
                TokenContext(title=str(index)),
            )
        with ThreadPoolExecutor(max_workers=4) as executor:
            actual = list(executor.map(render, range(12)))
        self.assertEqual(actual, [f"{i}\n{i}" for i in range(12)])

    def test_preamble_helpers_and_output(self):
        with patch.object(library, "get_python_preamble", return_value='print("setup")\ndef helper():\n    print("done")'):
            self.assertEqual(substitute_tokens("{mp.py: helper()}", self.context), "done")

    def test_python_custom_tokens_survive_context_copy(self):
        context = TokenContext(title="Demo", python_tokens={"greeting": 'context["title"].upper()'})
        self.assertEqual(substitute_tokens("{MP:Greeting}", context.copy()), "DEMO")
        self.assertIsNot(context.python_tokens, context.copy().python_tokens)

    def test_python_error_reports_source_line(self):
        with self.assertRaises(YAMLParseError) as caught:
            substitute_tokens("Header\nText\n{mp.py: 1 / 0}", self.context)
        self.assertEqual(caught.exception.line, 3)

    def test_system_exit_is_reported_without_exiting_app(self):
        with self.assertRaisesRegex(YAMLParseError, "requested exit"):
            substitute_tokens("{mp.py}raise SystemExit(2){/mp.py}", self.context)

    def test_unclosed_python_is_reported(self):
        for source in ['{mp.py: "value"', '{mp.py}print("value")']:
            with self.subTest(source=source), self.assertRaisesRegex(YAMLParseError, "[Uu]nclosed"):
                substitute_tokens(source, self.context)

    def test_plain_text_does_not_read_preferences(self):
        with patch.object(library, "get_python_preamble") as preamble:
            self.assertEqual(substitute_tokens("plain text", self.context), "plain text")
            self.assertEqual(substitute_tokens("{mp:title}", self.context), "Demo")
            preamble.assert_not_called()

    def test_external_interpreter_executes_snippets_and_preamble(self):
        # Distinguish the selected interpreter from the simulated frozen app.
        with patch("makeproject.template_engine.sys.executable", "/tmp/MakeProject.app/Contents/MacOS/MakeProject"), patch.object(
            library, "get_python_preamble", return_value='prefix = "external"'
        ):
            cases = {
                '{mp.py: f"{prefix}: {context[\'title\']}"}': "external: Demo",
                '{mp.py}\nvalue = {"a": 3}\nvalue["a"]\n{/mp.py}': "3",
                '{mp.py}return "returned"{/mp.py}': "returned",
                '{mp.py: print("printed")}': "printed",
            }
            for source, expected in cases.items():
                with self.subTest(source=source):
                    self.assertEqual(substitute_tokens(source, self.context), expected)

    def test_default_frozen_executable_is_not_launched(self):
        frozen = "/tmp/MakeProject.app/Contents/MacOS/MakeProject"
        with patch("makeproject.template_engine.sys.executable", frozen), patch.object(
            library, "get_python_interpreter_path", return_value=Path(frozen)
        ), patch("makeproject.template_engine.subprocess.run") as run:
            self.assertEqual(substitute_tokens("{mp.py: 2 + 2}", self.context), "4")
            run.assert_not_called()

    def test_external_timeout_has_clear_error(self):
        with patch("makeproject.template_engine.sys.executable", "/tmp/MakeProject"), patch(
            "makeproject.template_engine.subprocess.run", side_effect=subprocess.TimeoutExpired("python", 10)
        ):
            with self.assertRaisesRegex(YAMLParseError, "10-second"):
                substitute_tokens("{mp.py: 1}", self.context)

    def test_external_venv_with_same_underlying_binary_is_honored(self):
        with tempfile.TemporaryDirectory() as temp:
            selected = Path(temp) / "python"
            selected.symlink_to(Path(sys.executable).resolve())
            completed = subprocess.CompletedProcess([], 0, stdout='{"value": "selected"}', stderr="")
            with patch.object(library, "get_python_interpreter_path", return_value=selected), patch(
                "makeproject.template_engine.subprocess.run", return_value=completed
            ) as run:
                self.assertEqual(substitute_tokens("{mp.py: 1}", self.context), "selected")
                self.assertEqual(run.call_args.args[0][0], str(selected))


class TemplateTreeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name, value in [
            ("get_file_templates_dir", self.root),
            ("get_project_templates_dir", self.root / "projects"),
            ("get_python_preamble", ""),
            ("get_python_interpreter_path", Path(sys.executable)),
        ]:
            patched = patch.object(library, name, return_value=value)
            patched.start()
            self.addCleanup(patched.stop)
        patched = patch.object(library, "_ensure_app_support_dir")
        patched.start()
        self.addCleanup(patched.stop)
        self.context = TokenContext(title="Demo")

    def write_template(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)

    def test_inline_python_in_actual_file_template(self):
        self.write_template("main.txt", '{mp.py: f"{context[\'file_stem\']}: {context[\'title\']}"}')
        tree = build_file_tree([{"file_template": "main.txt"}], self.context)
        self.assertEqual(tree.children[0].content, "main: Demo")

    def test_spaced_python_in_typst_file_template_preview_and_generated_file(self):
        source = "// Header\n" * 11 + "title: [{mp:title}],\nvenue: [Conference],\ndate: [{ mp.py: 2+3 }],\n"
        self.write_template("presentation.typ", source)
        data = [{"file": "talk.typ", "template": "presentation.typ"}]
        for preview in (False, True):
            with self.subTest(preview=preview):
                tree = build_file_tree(data, self.context, allow_missing_templates=preview)
                self.assertEqual(tree.children[0].content.splitlines()[13], "date: [5],")
        output = self.root / "generated"
        success, message = generate_project(tree, output)
        self.assertTrue(success, message)
        self.assertEqual((output / "talk.typ").read_text().splitlines()[13], "date: [5],")

    def test_explicit_template_name_is_tokenized_and_file_context_is_destination(self):
        self.write_template("main.txt", "{mp:filename}/{mp:file_stem}/{mp:file_ext}")
        self.context["source"] = "main.txt"
        tree = build_file_tree([{"file": "renamed.md", "template": "{mp:source}"}], self.context)
        self.assertEqual(tree.children[0].content, "renamed.md/renamed/.md")

    def test_explicit_binary_template_preserves_bytes(self):
        content = b"\x89PNG\x00\xff{mp:title}"
        self.write_template("image.png", content)
        tree = build_file_tree([{"file": "logo.png", "template": "image.png"}], self.context)
        self.assertTrue(tree.children[0].is_binary)
        self.assertEqual(tree.children[0].content, content)

    def test_unknown_binary_extension_is_detected(self):
        content = b"\x80\xff\x00"
        self.write_template("data.custom", content)
        tree = build_file_tree([{"file_template": "data.custom"}], self.context)
        self.assertEqual(tree.children[0].content, content)
        self.assertTrue(tree.children[0].is_binary)

    def test_folder_template_preserves_nested_paths(self):
        self.write_template("web/subfolder/main.py", "{mp:filename}")
        self.write_template("web/index.html", "{mp:title}")
        tree = build_file_tree([{"folder_template": "web"}], self.context)
        nodes = {node.name: node for node in tree.children}
        self.assertEqual(nodes["index.html"].content, "Demo")
        self.assertTrue(nodes["subfolder"].is_folder)
        self.assertEqual(nodes["subfolder"].children[0].name, "main.py")
        self.assertEqual(nodes["subfolder"].children[0].content, "main.py")

    def test_nested_folder_reference_removes_full_prefix(self):
        self.write_template("web/nested/a.txt", "a")
        tree = build_file_tree([{"folder": "output", "template": "web/nested"}], self.context)
        self.assertEqual(tree.children[0].children[0].name, "a.txt")

    def test_missing_file_template_fails_generation_but_allows_preview(self):
        for item in [{"file_template": "absent.txt"}, {"file": "out.txt", "template": "absent.txt"}]:
            with self.subTest(item=item):
                with self.assertRaisesRegex(YAMLParseError, "not found"):
                    build_file_tree([item], self.context)
                tree = build_file_tree([item], self.context, allow_missing_templates=True)
                self.assertEqual(tree.children[0].content, "")

    def test_file_template_error_names_source_and_line(self):
        self.write_template("broken.txt", "Line one\n{mp.py: 1 / 0}")
        with self.assertRaises(YAMLParseError) as caught:
            build_file_tree([{"file_template": "broken.txt"}], self.context)
        self.assertEqual(caught.exception.template_name, "broken.txt")
        self.assertEqual(caught.exception.template_line, 2)

    def test_template_read_does_not_load_unrelated_files(self):
        self.write_template("main.txt", "hello")
        with patch.object(library, "load_file_templates", side_effect=AssertionError("whole-library read")):
            self.assertEqual(get_file_template_content("main.txt"), "hello")
            tree = build_file_tree([{"file_template": "main.txt"}], self.context)
            self.assertEqual(tree.children[0].content, "hello")

    def test_python_items_support_final_expression(self):
        tree = build_file_tree([{"python": '[{"file": "a.txt", "content": "hello"}]'}], self.context)
        self.assertEqual(tree.children[0].content, "hello")


class YamlAndGenerationTests(unittest.TestCase):
    def test_yaml_preserves_makefile_tabs_and_trailing_newline(self):
        data, error = parse_yaml("- file: Makefile\n  content: |\n    target:\n    \techo hello\n")
        self.assertIsNone(error)
        self.assertEqual(data[0]["content"], "target:\n\techo hello\n")

    def test_yaml_does_not_rewrite_token_like_lines_inside_literal(self):
        data, error = parse_yaml("- file: example.txt\n  content: |\n    - {mp:title}\n")
        self.assertIsNone(error)
        self.assertEqual(data[0]["content"], "- {mp:title}\n")

    def test_yaml_reader_errors_return_message(self):
        data, error = parse_yaml("\x00")
        self.assertIsNone(data)
        self.assertIn("Invalid YAML", error)

    def test_file_can_explicitly_overwrite_existing_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "item").mkdir()
            (path / "item" / "old.txt").write_text("old")
            root = FileNode("root", is_folder=True, children=[FileNode("item", "new")])
            success, message = generate_project(root, path, conflict_callback=lambda *_: "overwrite")
            self.assertTrue(success, message)
            self.assertEqual((path / "item").read_text(), "new")

    def test_keep_both_applies_to_folder_conflict(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "folder").mkdir()
            root = FileNode("root", is_folder=True, children=[
                FileNode("folder", is_folder=True, children=[FileNode("new.txt", "new")]),
            ])
            success, message = generate_project(root, path, conflict_callback=lambda *_: "keep")
            self.assertTrue(success, message)
            self.assertTrue((path / "folder (1)" / "new.txt").exists())
            self.assertFalse((path / "folder" / "new.txt").exists())

    def test_generation_rejects_path_escape_before_any_write(self):
        with tempfile.TemporaryDirectory() as temp:
            for name in ["../escape.txt", "/tmp/escape.txt", "..", "a/b", "a\\b"]:
                with self.subTest(name=name):
                    root = FileNode("root", is_folder=True, children=[
                        FileNode("first.txt", "first"), FileNode(name, "escaped"),
                    ])
                    success, message = generate_project(root, temp)
                    self.assertFalse(success)
                    self.assertIn("Invalid generated filename", message)
                    self.assertFalse((Path(temp) / "first.txt").exists())

    def test_generation_does_not_follow_existing_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            output = path / "output"
            output.mkdir()
            external = path / "external.txt"
            external.write_text("original")
            (output / "linked.txt").symlink_to(external)
            root = FileNode("root", is_folder=True, children=[FileNode("linked.txt", "new")])
            success, message = generate_project(root, output)
            self.assertFalse(success)
            self.assertIn("symbolic link", message)
            self.assertEqual(external.read_text(), "original")
            success, message = generate_project(root, output, conflict_callback=lambda *_: "overwrite")
            self.assertTrue(success, message)
            self.assertEqual(external.read_text(), "original")
            self.assertEqual((output / "linked.txt").read_text(), "new")

    def test_cancellation_stops_before_writing_subsequent_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = FileNode("root", is_folder=True, children=[
                FileNode("first.txt", "first"), FileNode("second.txt", "second"),
            ])
            cancelled = False

            def on_progress(current, total):
                nonlocal cancelled
                cancelled = True

            success, message = generate_project(
                root, temp, progress_callback=on_progress,
                cancellation_callback=lambda: cancelled,
            )
            self.assertFalse(success)
            self.assertEqual(message, "Generation cancelled.")
            self.assertTrue((Path(temp) / "first.txt").exists())
            self.assertFalse((Path(temp) / "second.txt").exists())

    def test_initial_cancellation_makes_no_filesystem_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "new-directory"
            root = FileNode("root", is_folder=True, children=[FileNode("file.txt", "text")])
            success, message = generate_project(root, output, cancellation_callback=lambda: True)
            self.assertFalse(success)
            self.assertEqual(message, "Generation cancelled.")
            self.assertFalse(output.exists())

    def test_failed_atomic_replace_preserves_original_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            original = path / "file.txt"
            original.write_text("original")
            root = FileNode("root", is_folder=True, children=[FileNode("file.txt", "replacement")])
            with patch("makeproject.template_engine.os.replace", side_effect=OSError("disk failure")):
                success, message = generate_project(root, path, conflict_callback=lambda *_: "overwrite")
            self.assertFalse(success)
            self.assertIn("disk failure", message)
            self.assertEqual(original.read_text(), "original")
            self.assertEqual(list(path.iterdir()), [original])

    def test_failed_staging_write_preserves_original(self):
        class FailingWriter(io.BufferedWriter):
            def write(self, data):
                super().write(data[:3])
                raise OSError("write failed")

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            original = path / "file.txt"
            original.write_text("original")
            root = FileNode("root", is_folder=True, children=[FileNode("file.txt", "replacement")])
            with patch(
                "makeproject.template_engine.os.fdopen",
                side_effect=lambda fd, mode: FailingWriter(io.FileIO(fd, mode)),
            ):
                success, message = generate_project(root, path, conflict_callback=lambda *_: "overwrite")
            self.assertFalse(success)
            self.assertIn("write failed", message)
            self.assertEqual(original.read_text(), "original")
            self.assertEqual(list(path.iterdir()), [original])

    def test_atomic_overwrite_preserves_existing_executable_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            original = path / "run.sh"
            original.write_text("old")
            original.chmod(0o755)
            root = FileNode("root", is_folder=True, children=[FileNode("run.sh", "new")])
            success, message = generate_project(root, path, conflict_callback=lambda *_: "overwrite")
            self.assertTrue(success, message)
            self.assertEqual(original.stat().st_mode & 0o777, 0o755)

    def test_cancellation_after_staging_preserves_original(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            original = path / "file.txt"
            original.write_text("original")
            root = FileNode("root", is_folder=True, children=[FileNode("file.txt", "replacement")])
            success, message = generate_project(
                root, path, conflict_callback=lambda *_: "overwrite",
                cancellation_callback=lambda: any(path.glob(".makeproject-*.tmp")),
            )
            self.assertFalse(success)
            self.assertEqual(message, "Generation cancelled.")
            self.assertEqual(original.read_text(), "original")
            self.assertEqual(list(path.iterdir()), [original])

    def test_failed_directory_to_file_replace_restores_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            original = path / "item"
            original.mkdir()
            (original / "old.txt").write_text("original")
            root = FileNode("root", is_folder=True, children=[FileNode("item", "replacement")])
            with patch("makeproject.template_engine.os.replace", side_effect=OSError("disk failure")):
                success, message = generate_project(root, path, conflict_callback=lambda *_: "overwrite")
            self.assertFalse(success)
            self.assertIn("disk failure", message)
            self.assertEqual((original / "old.txt").read_text(), "original")
            self.assertEqual(list(path.iterdir()), [original])


if __name__ == "__main__":
    unittest.main()
