"""Completion edits must preserve syntax while using only supplied names."""

import unittest

import yaml

from makeproject.completion import get_completions


class CompletionContextTests(unittest.TestCase):
    def complete(self, marked, **kwargs):
        before, after = marked.split("¦")
        line = before + after
        result = get_completions(line, len(before), **kwargs)
        return line, result

    def apply(self, marked, label, **kwargs):
        line, result = self.complete(marked, **kwargs)
        self.assertIsNotNone(result)
        choices = {item.label: item for item in result.items}
        self.assertIn(label, choices)
        item = choices[label]
        return line[:result.start] + item.insert_text + line[result.end:], result, item

    def test_keyword_prefix_and_midword_edit_preserve_colon_and_value(self):
        actual, result, _ = self.apply("- fi¦le_template: original.py", "file_template", yaml_mode=True)
        self.assertEqual(actual, "- file_template: original.py")
        self.assertEqual(result.kind, "keyword")
        actual, _, _ = self.apply("- fi¦", "file_template", yaml_mode=True)
        self.assertEqual(actual, "- file_template: ")

    def test_empty_list_item_suggests_item_keywords(self):
        _, result = self.complete("  - ¦", yaml_mode=True)
        self.assertIn("folder_template", [item.label for item in result.items])
        self.assertNotIn("title", [item.label for item in result.items])

    def test_blank_line_needs_manual_invocation(self):
        _, result = self.complete("  ¦", yaml_mode=True)
        self.assertIsNone(result)
        _, result = self.complete("  ¦", yaml_mode=True, manual=True)
        self.assertIsNotNone(result)

    def test_keyword_suggestions_follow_owner(self):
        for preceding, expected in (
            (["- file: article.tex"], {"template", "content"}),
            (["- folder: assets"], {"template", "contents"}),
            (["- project_template: base"], {"title", "description"}),
        ):
            with self.subTest(preceding=preceding):
                _, result = self.complete("  ¦", yaml_mode=True, preceding_lines=preceding, manual=True)
                self.assertEqual({item.label for item in result.items}, expected)

    def test_keywords_are_case_insensitive(self):
        actual, _, _ = self.apply("- FiLe_T¦", "file_template", yaml_mode=True)
        self.assertEqual(actual, "- file_template: ")

    def test_file_template_names_filter_by_basename_and_full_path(self):
        names = ["python/main.py", "web/index.html", "main.txt"]
        _, result = self.complete("- file_template: ma¦", yaml_mode=True, file_templates=names)
        self.assertEqual({item.label for item in result.items}, {"python/main.py", "main.txt"})
        actual, _, _ = self.apply("- file_template: py¦", "python/main.py", yaml_mode=True, file_templates=names)
        self.assertEqual(actual, "- file_template: python/main.py")

    def test_matching_output_filename_is_ranked_first(self):
        _, result = self.complete("  template: ¦", yaml_mode=True,
                                  preceding_lines=["- file: main.py"],
                                  file_templates=["aaa.txt", "another.py", "python/main.py"])
        self.assertEqual([item.label for item in result.items], ["python/main.py", "another.py", "aaa.txt"])

    def test_exact_template_path_outranks_nested_same_basename(self):
        _, result = self.complete("  template: ¦", yaml_mode=True,
                                  preceding_lines=["- file: presentation.typ"],
                                  file_templates=["preamble/presentation.typ", "presentation.typ", "other.typ"])
        self.assertEqual([item.label for item in result.items],
                         ["presentation.typ", "preamble/presentation.typ", "other.typ"])

    def test_folder_template_only_suggests_folders(self):
        _, result = self.complete("- folder_template: ¦", yaml_mode=True,
                                  file_templates=["main.py"], folders=["python", "web/assets"])
        self.assertEqual([item.label for item in result.items], ["python", "web/assets"])

    def test_folder_property_template_only_suggests_folders(self):
        _, result = self.complete("  template: ¦", yaml_mode=True,
                                  preceding_lines=["- folder: assets", "  contents:", "    - logo.png"],
                                  file_templates=["main.py"], folders=["images"])
        self.assertEqual([item.label for item in result.items], ["images"])

    def test_new_list_item_does_not_inherit_previous_folder_context(self):
        _, result = self.complete("- file_template: ¦", yaml_mode=True,
                                  preceding_lines=["- folder: assets"],
                                  file_templates=["main.py"], folders=["images"])
        self.assertEqual([item.label for item in result.items], ["main.py"])

    def test_project_template_only_suggests_projects(self):
        actual, result, _ = self.apply("- project_template: Pres¦", "Presentation [Typst]", yaml_mode=True,
                                       file_templates=["presentation.typ"], project_templates=["Presentation [Typst]"])
        self.assertEqual(yaml.safe_load(actual), [{"project_template": "Presentation [Typst]"}])
        self.assertEqual(result.items[0].detail, "Project template")

    def test_template_scalar_suffix_is_replaced_and_comment_preserved(self):
        actual, _, _ = self.apply("  template: ma¦in-old.py  # keep this", "main.py", yaml_mode=True,
                                  file_templates=["main.py"])
        self.assertEqual(actual, "  template: main.py  # keep this")

    def test_quoted_scalar_suffix_does_not_duplicate_quote(self):
        actual, _, _ = self.apply('  template: "py¦thon/old.py" # keep', "python/main.py", yaml_mode=True,
                                  file_templates=["python/main.py"])
        self.assertEqual(actual, '  template: "python/main.py" # keep')

    def test_unclosed_quote_is_closed(self):
        actual, _, _ = self.apply('  template: "py¦', "python/main.py", yaml_mode=True,
                                  file_templates=["python/main.py"])
        self.assertEqual(actual, '  template: "python/main.py"')

    def test_no_completion_after_closing_quote_or_in_comment(self):
        for marked in ('template: "main.py" ¦', 'template: main.py # ma¦'):
            with self.subTest(marked=marked):
                _, result = self.complete(marked, yaml_mode=True, file_templates=["main.py"], manual=True)
                self.assertIsNone(result)

    def test_path_completion_adds_missing_space_after_colon(self):
        actual, _, _ = self.apply("template:ma¦", "main.py", yaml_mode=True, file_templates=["main.py"])
        self.assertEqual(actual, "template: main.py")

    def test_unsafe_and_yaml_reserved_names_are_quoted(self):
        for name in ('Project: A #1', "true", "123", "2026-12-31", "space name", 'quote"name.py', "日本.typ", ".nan", ".INF", ".5"):
            with self.subTest(name=name):
                actual, _, _ = self.apply("- file_template: ¦", name, yaml_mode=True, file_templates=[name])
                self.assertEqual(yaml.safe_load(actual), [{"file_template": name}])

    def test_single_quote_style_and_escaping_preserved(self):
        actual, _, _ = self.apply("template: 'report¦' # note", "report's.typ", yaml_mode=True,
                                  file_templates=["report's.typ"])
        self.assertEqual(actual, "template: 'report''s.typ' # note")
        self.assertEqual(yaml.safe_load(actual)["template"], "report's.typ")

    def test_double_quote_escaped_prefix_is_decoded_for_matching(self):
        actual, _, _ = self.apply('template: "a\\"¦"', 'a"b.py', yaml_mode=True, file_templates=['a"b.py'])
        self.assertEqual(yaml.safe_load(actual)["template"], 'a"b.py')

    def test_empty_value_before_comment_keeps_comment_separator(self):
        actual, _, _ = self.apply("template: ¦# note", "main.py", yaml_mode=True, file_templates=["main.py"])
        self.assertEqual(actual, "template: main.py # note")

    def test_literals_and_comments_do_not_suggest_yaml_keywords(self):
        for marked, preceding in (
            ("# fi¦", []),
            ("    file_t¦", ["- file: demo", "  content: |"]),
            ("    template: ¦", ["- python: |", "    import os"]),
            ("    file_t¦", ["- file: demo", "  content: >-", "    words"]),
        ):
            with self.subTest(marked=marked, preceding=preceding):
                _, result = self.complete(marked, yaml_mode=True, preceding_lines=preceding,
                                          file_templates=["main.py"], manual=True)
                self.assertIsNone(result)

    def test_scalar_dedent_allows_mapping_sibling_completion(self):
        _, result = self.complete("  tem¦", yaml_mode=True,
                                  preceding_lines=["- file: demo", "  content: |", "    hello"])
        self.assertEqual([item.label for item in result.items], ["template"])

    def test_sequence_scalar_uses_mapping_key_column_not_dash_column(self):
        _, result = self.complete("  file_t¦", yaml_mode=True, preceding_lines=["- python: |"])
        self.assertIsNotNone(result)  # Same indentation as `python`: a sibling YAML property.
        _, result = self.complete("    file_t¦", yaml_mode=True, preceding_lines=["- python: |"])
        self.assertIsNone(result)

    def test_normal_file_text_does_not_suggest_yaml_keywords(self):
        _, result = self.complete("file_t¦", yaml_mode=False, manual=True)
        self.assertIsNone(result)

    def test_builtin_and_custom_tokens_suggest_in_file_templates(self):
        actual, result, _ = self.apply("title: [{mp:ti¦}],", "title")
        self.assertEqual(actual, "title: [{mp:title}],")
        self.assertEqual(result.kind, "token")
        actual, _, _ = self.apply("author: [{ mp:au¦ }],", "author", tokens=["author"])
        self.assertEqual(actual, "author: [{ mp:author }],")

    def test_mid_token_suffix_and_closing_whitespace_are_preserved(self):
        actual, _, _ = self.apply("{ MP:fi¦lename\t}", "filename")
        self.assertEqual(actual, "{ MP:filename\t}")

    def test_tokens_inside_yaml_literal_are_allowed(self):
        actual, _, _ = self.apply("    {mp:ti¦}", "title", yaml_mode=True,
                                  preceding_lines=["- file: demo", "  content: |"])
        self.assertEqual(actual, "    {mp:title}")

    def test_token_names_are_case_insensitive_and_deduplicated(self):
        _, result = self.complete("{mp:ti¦", tokens=["TITLE", "title", "time"])
        self.assertEqual([item.label for item in result.items], ["time", "title"])

    def test_prefix_completion_adds_delimiters_once(self):
        actual, _, _ = self.apply("title: [{ mp¦}],", "{mp:title}")
        self.assertEqual(actual, "title: [{ mp:title}],")

    def test_python_expression_completion_places_caret_before_closing_brace(self):
        actual, result, item = self.apply("{mp.p¦}", "{mp.py: …}")
        self.assertEqual(actual, "{mp.py: }")
        self.assertEqual(actual[result.start + item.cursor_offset:], "}")

    def test_python_block_completion_preserves_indentation(self):
        actual, result, item = self.apply("    {mp.p¦}", "{mp.py} … {/mp.py}")
        self.assertEqual(actual, "    {mp.py}\n        \n    {/mp.py}")
        self.assertEqual(actual[result.start + item.cursor_offset:], "\n    {/mp.py}")

    def test_bare_brace_is_quiet_until_manually_requested(self):
        _, result = self.complete("{¦")
        self.assertIsNone(result)
        _, result = self.complete("{¦", manual=True)
        self.assertIsNotNone(result)

    def test_python_character_offsets_after_non_bmp_text(self):
        actual, result, _ = self.apply("😀 {mp:ti¦}", "title")
        self.assertEqual(actual, "😀 {mp:title}")
        self.assertEqual(result.start, 6)


if __name__ == "__main__":
    unittest.main()
