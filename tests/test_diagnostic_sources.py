"""Clickable diagnostics identify the editable source, including nested includes."""

from pathlib import Path
import sys

import yaml

from makeproject import library
from makeproject.template_engine import (
    TokenContext, YAMLParseError, build_file_tree, parse_yaml, substitute_tokens,
)
from test_library import StorageTestCase


class DiagnosticSourceTests(StorageTestCase):
    def setUp(self):
        super().setUp()
        library.set_python_interpreter_path(Path(sys.executable))
        self.context = TokenContext(title="Demo")

    def render_error(self, source):
        data, parse_error = parse_yaml(source)
        self.assertIsNone(parse_error)
        with self.assertRaises(YAMLParseError) as caught:
            build_file_tree(data, self.context)
        return caught.exception

    def test_file_python_key_error_identifies_template_kind_and_source_line(self):
        library.save_file_template("preamble/base.cls", "Header\n\n{mp.py: context['Template Base']}\n")
        error = self.render_error("- file_template: preamble/base.cls")
        self.assertEqual((error.template_kind, error.template_name, error.template_line),
                         ("file_template", "preamble/base.cls", 3))
        self.assertIn('template "preamble/base.cls", line 3', str(error))
        self.assertIn("Template Base", str(error))

    def test_nested_includes_preserve_innermost_file_even_with_same_project_name(self):
        library.save_project_template("Outer", "- project_template: Middle")
        library.save_project_template("Middle", "- project_template: nested/same.cls")
        library.save_project_template("nested/same.cls", "# Header\n- file_template: nested/same.cls")
        library.save_file_template("nested/same.cls", "Header\n{mp.py: 1 / 0}")
        error = self.render_error("- project_template: Outer")
        self.assertEqual((error.template_kind, error.template_name, error.template_line),
                         ("file_template", "nested/same.cls", 2))

    def test_included_project_syntax_error_distinguishes_same_named_file(self):
        library.save_project_template("nested/same.cls", "# Header\n- file: [\n")
        library.save_file_template("nested/same.cls", "Valid text")
        error = self.render_error("- project_template: nested/same.cls")
        self.assertEqual((error.template_kind, error.template_name),
                         ("project_template", "nested/same.cls"))
        self.assertEqual(error.template_line, 3)

    def test_nested_project_runtime_error_uses_its_document_line(self):
        library.save_project_template("Outer", "- project_template: Inner")
        library.save_project_template("Inner", "# Header\n\n- file: readme.txt\n  content: '{mp.py: 1 / 0}'\n")
        error = self.render_error("- project_template: Outer")
        self.assertEqual((error.template_kind, error.template_name, error.template_line),
                         ("project_template", "Inner", 4))

    def test_current_yaml_runtime_errors_use_document_lines(self):
        for value, expected in (("'{mp.py: 1 / 0}'", 4), ("'{mp:missing}'", 4),
                                ("|\n    Header\n    {mp:missing}\n", 6),
                                (">\n    Header\n    {mp:missing}\n", 6),
                                ("'Header\n    {mp:missing}'", 5)):
            with self.subTest(value=value):
                error = self.render_error("# Header\n\n- file: readme.txt\n  content: " + value)
                self.assertIsNone(error.template_name)
                self.assertEqual(error.line, expected)

    def test_missing_template_points_to_reference_instead_of_nonexistent_file(self):
        error = self.render_error("# Header\n\n- file: readme.txt\n  template: missing.txt")
        self.assertEqual(error.line, 4)
        self.assertIsNone(error.template_name)
        self.assertIsNone(error.template_kind)

    def test_invalid_keyword_points_to_its_key_after_other_fields(self):
        error = self.render_error("# Header\n- file: readme.txt\n  file-template: missing.txt")
        self.assertEqual(error.line, 3)
        self.assertIn('Unknown keyword "file-template"', str(error))

    def test_python_generated_yaml_errors_point_to_the_producer(self):
        source = '# Header\n\n- python: |\n    "- file: generated.txt\\n  content: \'{mp:missing}\'"\n'
        error = self.render_error(source)
        self.assertEqual(error.line, 3)
        self.assertIsNone(error.template_name)

    def test_unknown_token_line_is_not_shifted_by_previous_python_output(self):
        source = "{mp.py: 'generated\\n' * 15}\n{mp:missing}"
        with self.assertRaises(YAMLParseError) as caught:
            substitute_tokens(source, self.context)
        self.assertEqual(caught.exception.line, 2)
        error = self.render_error("# Header\n- file: readme.txt\n  content: |\n    " + source.replace("\n", "\n    "))
        self.assertEqual(error.line, 5)

    def test_safe_yaml_values_merges_and_aliases_keep_their_meaning(self):
        source = """defaults: &defaults
  text: hello
  count: 12
  enabled: true
  empty: null
files:
  - <<: *defaults
    file: readme.txt
    content: |
      Header
      line
alias: *defaults
"""
        actual, error = parse_yaml(source)
        self.assertIsNone(error)
        self.assertEqual(actual, yaml.safe_load(source))
        self.assertIs(actual["defaults"], actual["alias"])
        _, unsafe_error = parse_yaml("!!python/object/apply:os.system ['echo unsafe']")
        self.assertIn("Invalid YAML", unsafe_error)
