"""Exercise the release-note CLI as the build and release workflow uses it."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_changelog import HISTORY


SCRIPT = Path(__file__).resolve().parent.parent / "scripts/release_notes.py"


class ReleaseNotesCommandTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "CHANGELOG.md"
        self.source.write_text(HISTORY, encoding="utf-8")

    def run_command(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), "--changelog", str(self.source), *args],
                              cwd=self.root, capture_output=True, text=True)

    def test_check_and_extract_same_version_without_network_or_publishing(self):
        checked = self.run_command("--version", "2.7.5", "--check")
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertIn("valid for MakeProject 2.7.5", checked.stdout)
        extracted = self.run_command("--version", "v2.7.5")
        self.assertEqual(extracted.returncode, 0, extracted.stderr)
        self.assertEqual(extracted.stdout,
                         "## [2.7.5] - 2026-12-02\n\n### Improved\n- Shared drag destination tint.\n")

    def test_output_creates_parent_directory_and_matches_stdout(self):
        destination = self.root / "dist" / "RELEASE_NOTES.md"
        written = self.run_command("--version", "2.7.6", "--output", str(destination))
        printed = self.run_command("--version", "2.7.6")
        self.assertEqual(written.returncode, 0, written.stderr)
        self.assertEqual(written.stdout, "")
        self.assertEqual(destination.read_text(encoding="utf-8"), printed.stdout)

    def test_missing_release_fails_without_replacing_existing_output(self):
        destination = self.root / "notes.md"
        destination.write_text("keep existing notes", encoding="utf-8")
        result = self.run_command("--version", "99.0.0", "--output", str(destination))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no entry for version 99.0.0", result.stderr)
        self.assertEqual(destination.read_text(), "keep existing notes")

    def test_output_cannot_overwrite_canonical_history(self):
        result = self.run_command("--version", "2.7.6", "--output", str(self.source))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must not replace", result.stderr)
        self.assertEqual(self.source.read_text(), HISTORY)


if __name__ == "__main__":
    unittest.main()
