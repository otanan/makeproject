"""The starter template works with an empty library and explains keyword typos."""

import ast

from makeproject import library
from makeproject.preview import PreviewBuilder, PreviewRequest
from makeproject.template_engine import (
    DEFAULT_YAML, TokenContext, YAMLParseError, build_file_tree,
    build_token_context, generate_project, parse_template_metadata, parse_yaml,
)
from test_library import StorageTestCase


def files_by_path(root, prefix=""):
    files = {}
    for child in root.children:
        path = f"{prefix}{child.name}"
        if child.is_folder:
            files.update(files_by_path(child, path + "/"))
        else:
            files[path] = child.content
    return files


class StarterTemplateTests(StorageTestCase):
    def default_context(self, **overrides):
        metadata = parse_template_metadata(DEFAULT_YAML)
        fields = {field.token: field.default for field in metadata.fields}
        fields.update(overrides)
        return build_token_context(None, title="Example Project", extra_tokens=fields)

    def test_starter_renders_without_custom_tokens_or_file_templates(self):
        self.assertEqual(library.load_custom_tokens(), {})
        self.assertEqual(library.list_file_template_names(), [])
        self.assertNotIn(library.PYTHON_INTERPRETER_PREF_KEY, library.load_preferences())
        data, error = parse_yaml(DEFAULT_YAML)
        self.assertIsNone(error)
        tree = build_file_tree(data, self.default_context())
        files = files_by_path(tree)
        self.assertIn("# Example Project", files["README.md"])
        self.assertIn("you@example.com", files["README.md"])
        self.assertIn("2 + 3 = 5", files["README.md"])
        self.assertNotIn("{mp", files["README.md"])
        ast.parse(files["src/main.py"])
        self.assertIn("Hello, world!", files["src/main.py"])
        for index in range(3):
            self.assertIn(f"Quiz {index}.tex", files)

    def test_email_field_uses_the_value_entered_in_details(self):
        data, error = parse_yaml(DEFAULT_YAML)
        self.assertIsNone(error)
        tree = build_file_tree(data, self.default_context(email="writer@example.org"))
        self.assertIn("writer@example.org", files_by_path(tree)["README.md"])

    def test_starter_preview_and_generation_need_no_seeded_templates(self):
        metadata = parse_template_metadata(DEFAULT_YAML)
        fields = {field.token: field.default for field in metadata.fields}
        result = PreviewBuilder()(PreviewRequest(1, DEFAULT_YAML, "Example Project", fields))
        self.assertIsNone(result.error)
        self.assertFalse(result.warning)
        output = self.base / "generated"
        success, message = generate_project(result.tree, output)
        self.assertTrue(success, message)
        self.assertIn("2 + 3 = 5", (output / "README.md").read_text())
        self.assertTrue((output / "src/tests").is_dir())


class KeywordDiagnosticTests(StorageTestCase):
    def test_hyphenated_template_keywords_explain_the_underscore(self):
        for keyword in ("file-template", "folder-template", "project-template"):
            with self.subTest(keyword=keyword), self.assertRaises(YAMLParseError) as caught:
                build_file_tree([{keyword: "typst/proposal.typ"}], TokenContext(title="Demo"))
            message = str(caught.exception)
            self.assertIn(f'Unknown keyword "{keyword}"', message)
            self.assertIn(f'Use "{keyword.replace("-", "_")}"', message)
            self.assertIn("underscore", message)
            self.assertNotIn("not found", message)

    def test_correct_keyword_resolves_nested_file_template_and_python(self):
        library.save_file_template("typst/proposal.typ", "Answer: {mp.py: 2 + 3}")
        data, error = parse_yaml("- file_template: typst/proposal.typ")
        self.assertIsNone(error)
        tree = build_file_tree(data, TokenContext(title="Demo"))
        self.assertEqual(files_by_path(tree), {"proposal.typ": "Answer: 5"})

    def test_literal_shorthand_folder_names_are_still_allowed(self):
        tree = build_file_tree([{"file-template": ["child.txt"]}], TokenContext(title="Demo"))
        self.assertEqual(files_by_path(tree), {"file-template/child.txt": ""})

    def test_included_project_typo_reports_its_template_and_line(self):
        library.save_project_template("broken", "# Included project\n- file-template: typst/proposal.typ\n")
        with self.assertRaises(YAMLParseError) as caught:
            build_file_tree([{"project_template": "broken"}], TokenContext(title="Demo"))
        self.assertEqual(caught.exception.template_name, "broken")
        self.assertEqual(caught.exception.template_line, 2)
        self.assertIn('Use "file_template"', str(caught.exception))
