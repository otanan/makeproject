import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import requests

from makeproject import updater


class UpdaterTests(unittest.TestCase):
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
