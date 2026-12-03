"""Release metadata reaches the update prompt; installed history works offline."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock, patch

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication

from makeproject import __version__, updater
from makeproject.ui.window import MakeProjectWindow
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class UpdateNavigationTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()
        for name in ("cleanup_updates", "get_app_path"):
            patcher = patch(f"makeproject.ui.window.{name}", return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = MakeProjectWindow()
        self.window.show()
        APP.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        if self.window._update_dialog:
            self.window._update_dialog.mark_finished(False, "Test finished")
            self.window._update_dialog.close()
        self.window._force_quit = True
        self.window.close()
        self.window._preview_controller._thread.join(2)
        self.window.deleteLater()
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_checker_metadata_and_download_url_reach_the_same_dialog(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.json.return_value = {
            "tag_name": "v99.0.0",
            "body": "### Added\n\n- Clearly visible release notes.\n",
            "published_at": "2026-12-02T12:00:00Z",
            "assets": [{"name": "MakeProject.zip", "browser_download_url": "https://example.com/MakeProject.zip"}],
        }
        checker = updater.UpdateChecker()
        with patch.object(updater.requests, "get", return_value=response), \
                patch("makeproject.ui.window.UpdateChecker", return_value=checker), \
                patch.object(checker, "start", side_effect=checker.run), \
                patch.object(self.window, "_download_update") as download:
            self.window._check_for_updates(manual=True)
            APP.processEvents()
            dialog = self.window._update_dialog
            self.assertIsNotNone(dialog)
            self.assertTrue(dialog.isVisible())
            from PyQt6.QtWidgets import QLabel, QTextBrowser
            labels = " ".join(label.text() for label in dialog.findChildren(QLabel))
            self.assertIn(__version__, labels)
            self.assertIn("99.0.0", labels)
            self.assertTrue(any("Clearly visible release notes." in view.toPlainText()
                                for view in dialog.findChildren(QTextBrowser)))
            dialog.update_button.click()
            download.assert_called_once_with("https://example.com/MakeProject.zip")

    def test_help_opens_reusable_offline_history(self):
        from PyQt6.QtWidgets import QComboBox, QMenu, QTextBrowser
        actions = [action for menu in self.window.menuBar().findChildren(QMenu)
                   for action in menu.actions()]
        action = next(action for action in actions if action.text() == "What's New...")
        with patch.object(updater.requests, "get", side_effect=AssertionError("History must work offline")):
            action.trigger()
            APP.processEvents()
            dialog = self.window._changelog_dialog
            self.assertTrue(dialog.isVisible())
            self.assertIsNone(dialog.findChild(QComboBox))
            self.assertGreater(len(dialog.date_groups), 1)
            self.assertIn(__version__, dialog.version_label.text())
            notes = " ".join(view.toPlainText() for view in dialog.findChildren(QTextBrowser))
            self.assertIn("update prompt", notes)
            self.assertIn("autocomplete", notes)
            dialog.search_field.setText("autocomplete")
            APP.processEvents()
            self.assertIn("matching", dialog.status_label.text())
            dialog.close()
            action.trigger()
            self.assertIs(self.window._changelog_dialog, dialog)
            self.assertTrue(dialog.isVisible())
