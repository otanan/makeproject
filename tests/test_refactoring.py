"""Template reference edits preserve source formatting and unrelated content."""

import unittest

import yaml

from makeproject.refactoring import ReferenceRewriteError, rewrite_template_references


class ReferenceRewriteTests(unittest.TestCase):
    def rewrite(self, source, kind="file", old="typst/proposal.typ", new="typst/paper.typ"):
        return rewrite_template_references(source, kind, old, new)

    def test_file_reference_forms_keep_comments_quotes_and_newlines(self):
        source = (
            '# typst/proposal.typ stays a comment\r\n'
            '- file_template: "typst/proposal.typ" # filename follows the template\r\n'
            "- file: result.typ\r\n  template: 'typst/proposal.typ'\r\n"
            '- file: typst/proposal.typ\r\n  content: "typst/proposal.typ"\r\n'
        )
        expected = source.replace('file_template: "typst/proposal.typ"', 'file_template: "typst/paper.typ"')
        expected = expected.replace("template: 'typst/proposal.typ'", "template: 'typst/paper.typ'")
        self.assertEqual(self.rewrite(source), expected)

    def test_nested_shorthand_folder_and_root_files_mapping(self):
        source = '''description: typst/proposal.typ
files:
  - Generated:
    - folder: preamble
      contents:
        - file_template: typst/proposal.typ
  - {file: output.typ, template: typst/proposal.typ}
'''
        result = self.rewrite(source)
        self.assertEqual(result.count("typst/paper.typ"), 2)
        self.assertIn("description: typst/proposal.typ", result)
        self.assertIn("{file: output.typ, template: typst/paper.typ}", result)

    def test_file_and_folder_template_library_roles_are_distinct(self):
        source = '''- file_template: old/a.typ
- folder_template: old
- folder: output
  template: old
  contents:
    - file: a.typ
      template: old/a.typ
- project_template: old/a.typ
- folder_template: older
- file_template: older/a.typ
'''
        result = self.rewrite(source, "folder", "old", "new/nested")
        self.assertIn("file_template: new/nested/a.typ", result)
        self.assertIn("folder_template: new/nested", result)
        self.assertIn("  template: new/nested\n", result)
        self.assertIn("      template: new/nested/a.typ", result)
        self.assertIn("project_template: old/a.typ", result)
        self.assertIn("folder_template: older", result)
        self.assertIn("file_template: older/a.typ", result)

    def test_project_rename_preserves_optional_yaml_extension(self):
        source = '''- project_template: Research/Proposal
- project_template: "Research/Proposal.yaml"
- file_template: Research/Proposal
- project_template: Research/Proposal-old
'''
        result = self.rewrite(source, "project", "Research/Proposal", "Research/Paper")
        self.assertIn("project_template: Research/Paper\n", result)
        self.assertIn('project_template: "Research/Paper.yaml"', result)
        self.assertIn("file_template: Research/Proposal", result)
        self.assertIn("project_template: Research/Proposal-old", result)

    def test_project_folder_move_changes_only_descendant_includes(self):
        source = '''- project_template: Research/Proposal.yaml
- project_template: Research/Nested/Talk
- file_template: Research/Proposal.yaml
- project_template: Researcher/Talk
'''
        result = self.rewrite(source, "project_folder", "Research", "Archive/Research")
        self.assertIn("project_template: Archive/Research/Proposal.yaml", result)
        self.assertIn("project_template: Archive/Research/Nested/Talk", result)
        self.assertIn("file_template: Research/Proposal.yaml", result)
        self.assertIn("project_template: Researcher/Talk", result)

    def test_escaped_quoted_names_retain_quote_style_and_yaml_meaning(self):
        source = '- file_template: "folder/old\\u0020name.typ" # keep\n'
        result = self.rewrite(source, "file", "folder/old name.typ", 'folder/a "quoted" name.typ')
        self.assertTrue(result.startswith('- file_template: "'))
        self.assertTrue(result.endswith(' # keep\n'))
        self.assertEqual(yaml.safe_load(result)[0]["file_template"], 'folder/a "quoted" name.typ')
        source = "- file_template: 'folder/John''s.typ'\n"
        result = self.rewrite(source, "file", "folder/John's.typ", "folder/Jane's.typ")
        self.assertEqual(result, "- file_template: 'folder/Jane''s.typ'\n")

    def test_plain_flow_values_are_quoted_when_new_name_requires_it(self):
        result = self.rewrite('- {file_template: old}\n', "file", "old", "a, b")
        self.assertEqual(yaml.safe_load(result), [{"file_template": "a, b"}])
        result = self.rewrite('- project_template: old\n', "project", "old", "yes")
        self.assertEqual(yaml.safe_load(result), [{"project_template": "yes"}])

    def test_yaml_scalar_values_match_the_names_used_by_the_engine(self):
        source = '- file_template: yes\n- file_template: 0x10\n'
        self.assertEqual(self.rewrite(source, "file", "yes", "other"), source)
        renamed = self.rewrite(source, "file", "True", "answer.txt")
        self.assertEqual(renamed, '- file_template: answer.txt\n- file_template: 0x10\n')
        renamed = self.rewrite(source, "file", "16", "number.txt")
        self.assertEqual(renamed, '- file_template: yes\n- file_template: number.txt\n')

    def test_block_reference_keeps_style_chomping_comment_and_blank_lines(self):
        for indicator in ("|", "|-", "|+", ">-", "|2-"):
            with self.subTest(style=indicator):
                source = f'- file_template: {indicator} # explanation\n    typst/proposal.typ\n\n- next.txt\n'
                result = self.rewrite(source)
                self.assertEqual(result, source.replace("    typst/proposal.typ", "    typst/paper.typ"))

    def test_content_python_output_names_and_dynamic_paths_are_untouched(self):
        source = '''- file: typst/proposal.typ
  template: typst/proposal.typ
  content: |
    - file_template: typst/proposal.typ
- python: |
    result = [{"file_template": "typst/proposal.typ"}]
- "typst/proposal.typ":
  - nested.txt
- file_template: "typst/{mp:title}.typ"
- file_template: "{mp.py: 'typst/proposal.typ'}"
'''
        self.assertEqual(self.rewrite(source), source)
        self.assertEqual(self.rewrite(source, "folder", "typst", "typeset"), source)

    def test_duplicate_keys_and_reference_only_aliases_are_edited_once(self):
        source = '''- file_template: typst/proposal.typ
  file_template: &proposal typst/proposal.typ
- file_template: *proposal
'''
        result = self.rewrite(source)
        self.assertEqual(result, source.replace("typst/proposal.typ", "typst/paper.typ"))
        self.assertEqual(yaml.safe_load(result)[1]["file_template"], "typst/paper.typ")

    def test_shared_anchor_in_unrelated_content_blocks_unsafe_rewrite(self):
        source = '''- file_template: &proposal typst/proposal.typ
- file: readme.txt
  content: *proposal
'''
        with self.assertRaisesRegex(ReferenceRewriteError, "anchor"):
            self.rewrite(source)

    def test_structural_tab_and_unquoted_token_folder_preserve_original_text(self):
        source = '- {mp:title}:\n\t- file_template: typst/proposal.typ # keep\n'
        self.assertEqual(self.rewrite(source), source.replace("typst/proposal.typ", "typst/paper.typ"))

    def test_backslash_separators_and_relative_prefix_are_retained(self):
        source = "- file_template: 'typst\\proposal.typ'\n- file_template: ./typst/proposal.typ\n"
        result = self.rewrite(source)
        self.assertIn("'typst\\paper.typ'", result)
        self.assertIn("./typst/paper.typ", result)

    def test_invalid_yaml_with_possible_references_fails_before_editing(self):
        with self.assertRaisesRegex(ReferenceRewriteError, "invalid YAML"):
            self.rewrite('- file_template: [unterminated')
        self.assertEqual(self.rewrite('unfinished ['), 'unfinished [')

    def test_nonreference_data_and_misses_are_returned_byte_for_byte(self):
        for source in ('', '# file_template: typst/proposal.typ\n', 'content: typst/proposal.typ\n',
                       '- file_template: other/proposal.typ\n'):
            with self.subTest(source=source):
                self.assertEqual(self.rewrite(source), source)

    def test_yaml_merge_reference_is_refactored_at_its_definition(self):
        source = '''base: &base
  file_template: typst/proposal.typ
files:
  - <<: *base
'''
        self.assertEqual(self.rewrite(source), source.replace("typst/proposal.typ", "typst/paper.typ"))

    def test_recursive_alias_does_not_loop(self):
        source = '''- &recursive
  folder: nested
  contents:
    - *recursive
    - file_template: typst/proposal.typ
'''
        self.assertEqual(self.rewrite(source), source.replace("typst/proposal.typ", "typst/paper.typ"))
