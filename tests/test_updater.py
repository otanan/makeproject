import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import requests

from makeproject import updater


class UpdaterTests(unittest.TestCase):
    def release_response(self, **metadata):
        response = MagicMock()
        response.__enter__.return_value = response
        response.json.return_value = {
            "tag_name": "v999.0.0",
            "assets": [{"name": "MakeProject.zip", "browser_download_url": "https://example.test/MakeProject.zip"}],
            **metadata,
        }
        return response

    def test_release_notes_are_returned_with_the_installable_asset(self):
        notes = "## What's new\n\n- Shared destination tint.\n- Faster folder navigation.\n"
        response = self.release_response(
            body=notes,
            html_url="https://github.com/otanan/makeproject/releases/tag/v999.0.0",
            published_at="2026-12-02T18:00:00Z",
            assets=[
                {"name": "source.zip", "browser_download_url": "https://example.test/source.zip"},
                {"name": "MakeProject.zip.sha256", "browser_download_url": "https://example.test/checksum"},
                {"name": "MakeProject.zip", "browser_download_url": "https://example.test/app.zip"},
            ],
        )
        with patch.object(updater.requests, "get", return_value=response) as get:
            result = updater.check_for_update()
        self.assertEqual(result, updater.UpdateInfo(
            version="v999.0.0",
            download_url="https://example.test/app.zip",
            release_notes=notes,
            release_url="https://github.com/otanan/makeproject/releases/tag/v999.0.0",
            published_at="2026-12-02T18:00:00Z",
        ))
        self.assertEqual(get.call_count, 1)
        response.raise_for_status.assert_called_once_with()

    def test_missing_release_notes_still_offer_the_update(self):
        with patch.object(updater.requests, "get", return_value=self.release_response()):
            result = updater.check_for_update()
        self.assertEqual(result, updater.UpdateInfo("v999.0.0", "https://example.test/MakeProject.zip"))

    def test_optional_metadata_ignores_null_and_non_string_values(self):
        for value in (None, 42, False, ["notes"], {"notes": "text"}):
            with self.subTest(value=value):
                response = self.release_response(body=value, html_url=value, published_at=value)
                with patch.object(updater.requests, "get", return_value=response):
                    result = updater.check_for_update()
                self.assertEqual(result.release_notes, "")
                self.assertEqual(result.release_url, "")
                self.assertEqual(result.published_at, "")
                self.assertEqual(result.download_url, "https://example.test/MakeProject.zip")

    def test_same_or_older_release_does_not_offer_update_even_with_notes(self):
        for tag in ("v2.7.5", "v2.6.0"):
            with self.subTest(tag=tag):
                response = self.release_response(tag_name=tag, body="Notes", assets=[])
                with patch.object(updater.requests, "get", return_value=response), \
                     patch.object(updater, "get_current_version", return_value="2.7.5"):
                    self.assertIsNone(updater.check_for_update())

    def test_background_checker_emits_complete_release_metadata(self):
        release = updater.UpdateInfo("v999.0.0", "app.zip", "- New feature", "https://example.test/release", "2026-12-02")
        checker = updater.UpdateChecker()
        received, errors, no_updates = [], [], []
        checker.update_available.connect(received.append)
        checker.error.connect(errors.append)
        checker.no_update.connect(lambda: no_updates.append(True))
        with patch.object(updater, "check_for_update", return_value=release):
            checker.run()
        self.assertEqual(received, [release])
        self.assertEqual(errors, [])
        self.assertEqual(no_updates, [])

    def test_background_checker_preserves_no_update_and_error_outcomes(self):
        checker = updater.UpdateChecker()
        received, errors, no_updates = [], [], []
        checker.update_available.connect(received.append)
        checker.error.connect(errors.append)
        checker.no_update.connect(lambda: no_updates.append(True))
        with patch.object(updater, "check_for_update", return_value=None):
            checker.run()
        with patch.object(updater, "check_for_update", side_effect=requests.Timeout("timeout")):
            checker.run()
        self.assertEqual(received, [])
        self.assertEqual(errors, ["timeout"])
        self.assertEqual(no_updates, [True])

    def test_network_failure_is_reported_not_treated_as_up_to_date(self):
        with patch.object(updater.requests, "get", side_effect=requests.Timeout("timeout")):
            with self.assertRaises(requests.Timeout):
                updater.check_for_update()

    def test_source_zip_is_not_an_installable_update(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.json.return_value = {"tag_name": "999.0", "zipball_url": "source.zip", "assets": []}
        with patch.object(updater.requests, "get", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "MakeProject.zip"):
                updater.check_for_update()

    def test_failed_copy_leaves_installed_app_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            old_app = Path(directory) / "MakeProject.app"
            old_app.mkdir()
            (old_app / "original").write_text("original")
            with patch.object(updater.shutil, "copytree", side_effect=OSError("disk full")):
                success, message = updater.replace_app(old_app, Path(directory) / "new.app")
            self.assertFalse(success)
            self.assertIn("disk full", message)
            self.assertEqual((old_app / "original").read_text(), "original")

    def test_failed_install_rename_restores_original(self):
        with tempfile.TemporaryDirectory() as directory:
            old_app = Path(directory) / "MakeProject.app"
            new_app = Path(directory) / "new.app"
            old_app.mkdir()
            new_app.mkdir()
            (old_app / "original").touch()
            (new_app / "replacement").touch()
            rename = Path.rename

            def failing_rename(source, target):
                if source.name == "MakeProject.app" and source.parent != Path(directory):
                    raise OSError("install rename failed")
                return rename(source, target)

            with patch.object(Path, "rename", failing_rename):
                success, _ = updater.replace_app(old_app, new_app)
            self.assertFalse(success)
            self.assertTrue((old_app / "original").exists())
            self.assertFalse((old_app / "replacement").exists())

    def test_writability_probe_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / ".update_test"
            marker.write_text("keep")
            self.assertTrue(updater.is_writable_location(Path(directory) / "MakeProject.app"))
            self.assertEqual(marker.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
