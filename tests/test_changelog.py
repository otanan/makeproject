"""Versioned release history is shared by the packaged UI and release tooling."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from makeproject import __version__, changelog


HISTORY = """# Changelog

All notable user-facing changes.

## [2.7.6] - 2026-12-02

### Added
- Read release notes before installing.

### Improved
- Browse older releases offline.

## [2.7.5] - 2026-12-02

### Improved
- Shared drag destination tint.

## [2.7.4] - 2026-12-01

### Changed
- Updated application icon.
"""


class ChangelogTests(unittest.TestCase):
    def test_parse_preserves_release_content_and_newest_first_order(self):
        entries = changelog.parse_changelog(HISTORY.replace("\n", "\r\n"))
        self.assertEqual([entry.version for entry in entries], ["2.7.6", "2.7.5", "2.7.4"])
        self.assertEqual(entries[0].date, "2026-12-02")
        self.assertEqual(entries[0].markdown,
                         "### Added\n- Read release notes before installing.\n\n"
                         "### Improved\n- Browse older releases offline.")
        self.assertNotIn("Shared drag", entries[0].as_markdown())
        self.assertTrue(entries[0].as_markdown().startswith("## [2.7.6] - 2026-12-02\n\n"))

    def test_headings_in_fenced_examples_are_not_parsed_as_releases(self):
        source = "## [2.7.6] - 2026-12-02\n\nExample:\n\n````markdown\n" \
                 "## [9.9.9] - 2026-12-02\n```\n````\n"
        entries = changelog.parse_changelog(source)
        self.assertEqual(len(entries), 1)
        self.assertIn("## [9.9.9]", entries[0].markdown)

    def test_invalid_ambiguous_or_empty_history_fails(self):
        cases = {
            "no releases": "# Changelog\nComing soon.",
            "missing date": "## [2.7.6]\n- New feature.",
            "invalid version": "## [banana] - 2026-12-02\n- New feature.",
            "invalid date": "## [2.7.6] - 2026-02-30\n- New feature.",
            "empty release": "## [2.7.6] - 2026-12-02\n\n### Added\n",
            "duplicate": HISTORY + "\n## [v2.7.4] - 2026-12-02\n- Same version.",
            "wrong order": HISTORY + "\n## [2.8.0] - 2026-12-02\n- Future version.",
            "unclosed code": "## [2.7.6] - 2026-12-02\n\n```python\nprint('example')",
        }
        for label, source in cases.items():
            with self.subTest(label=label), self.assertRaises(ValueError):
                changelog.parse_changelog(source)

    def test_skipped_updates_include_each_intervening_release(self):
        entries = changelog.parse_changelog(HISTORY)
        newer = changelog.changes_since("v2.7.3", through_version="v2.7.5", entries=entries)
        self.assertEqual([entry.version for entry in newer], ["2.7.5", "2.7.4"])
        self.assertEqual(changelog.changes_since("2.7.6", entries=entries), [])
        self.assertEqual(changelog.release_for_version("v2.7.5", entries).version, "2.7.5")
        with self.assertRaisesRegex(ValueError, "no entry"):
            changelog.release_for_version("2.8.0", entries)

    def test_packaged_history_wins_over_checkout_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "makeproject"
            package.mkdir()
            (root / "CHANGELOG.md").write_text(HISTORY, encoding="utf-8")
            (package / "CHANGELOG.md").write_text(
                "## [3.0.0] - 2026-12-02\n\n- Bundled history.\n", encoding="utf-8")
            with patch.object(changelog, "__file__", str(package / "changelog.py")):
                self.assertEqual(changelog.load_changelog()[0].version, "3.0.0")
                (package / "CHANGELOG.md").unlink()
                self.assertEqual(changelog.load_changelog()[0].version, "2.7.6")
                (root / "CHANGELOG.md").unlink()
                with self.assertRaises(OSError):
                    changelog.load_changelog()

    def test_current_application_version_has_release_notes(self):
        release = changelog.release_for_version(__version__)
        self.assertTrue(release.markdown.strip())


if __name__ == "__main__":
    unittest.main()
