"""Release notes remain readable, inert and available before an update."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch
import unittest

from PyQt6.QtCore import QEvent, Qt, QUrl
from PyQt6.QtGui import QTextDocument
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QSizeGrip

from makeproject import __version__
from makeproject.changelog import ReleaseNotes
from makeproject.styles import load_qss
from makeproject.ui.changelog_dialog import ChangelogDialog
from makeproject.ui.release_notes_view import ReleaseNotesBrowser
from makeproject.ui.update_dialog import UpdateDialog


APP = QApplication.instance() or QApplication([])


class ChangelogUiTests(unittest.TestCase):
    def setUp(self):
        self.old_style = APP.styleSheet()
        APP.setStyleSheet(load_qss("dark", 12))
        self.addCleanup(APP.setStyleSheet, self.old_style)

    def show(self, dialog):
        dialog.show()
        dialog.activateWindow()
        APP.processEvents()

        def close():
            if isinstance(dialog, UpdateDialog):
                dialog._is_updating = False
            dialog.close()
            dialog.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(close)
        return dialog

    def test_update_shows_formatted_notes_versions_and_release_date(self):
        dialog = self.show(UpdateDialog(
            "v3.0.0", release_notes="### Added\n\n- **Folder previews**\n- Better suggestions",
            current_version="2.9.0", published_at="2026-12-02T10:15:00Z",
        ))
        self.assertIn("3.0.0", dialog.message_label.text())
        self.assertIn("2.9.0", dialog.version_label.text())
        self.assertIn("2026-12-02", dialog.version_label.text())
        self.assertIn("Folder previews", dialog.notes_browser.toPlainText())
        self.assertNotIn("**Folder", dialog.notes_browser.toPlainText())
        self.assertTrue(dialog.notes_browser.isVisible())
        self.assertFalse(dialog.notes_placeholder.isVisible())
        self.assertIsNotNone(dialog.findChild(QSizeGrip))
        dialog.resize(800, 700)
        APP.processEvents()
        self.assertGreater(dialog.notes_browser.height(), 300)

    def test_missing_notes_are_honest_and_compact(self):
        dialog = self.show(UpdateDialog("3.0.0", release_notes=" \n", published_at="invalid"))
        self.assertFalse(dialog.notes_browser.isVisible())
        self.assertIn("No release notes", dialog.notes_placeholder.text())
        self.assertTrue(dialog.notes_placeholder.isVisible())
        self.assertLess(dialog.height(), 400)

    def test_updating_keeps_notes_and_user_window_size(self):
        dialog = self.show(UpdateDialog("3.0.0", release_notes="### Fixed\n\n- Reliable dragging"))
        dialog.resize(780, 670)
        APP.processEvents()
        size = dialog.size()
        spy = QSignalSpy(dialog.update_requested)
        dialog.update_button.click()
        self.assertEqual(len(spy), 1)
        self.assertEqual(dialog.size(), size)
        self.assertTrue(dialog.notes_browser.isVisible())
        self.assertIn("Reliable dragging", dialog.notes_browser.toPlainText())
        self.assertFalse(dialog.cancel_button.isEnabled())
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertTrue(dialog.isVisible())
        dialog.set_progress(37)
        self.assertEqual(dialog.progress_bar.value(), 37)
        dialog.mark_finished(False, "Could not download")
        self.assertTrue(dialog.update_button.isEnabled())
        self.assertTrue(dialog.cancel_button.isEnabled())
        self.assertEqual(dialog.status_label.text(), "Could not download")

    def test_history_shows_all_versions_grouped_by_date(self):
        entries = [
            ReleaseNotes(__version__, "2026-12-02", "### Added\n\n- Release history"),
            ReleaseNotes("2.0.0", "2026-11-29", "### Improved\n\n- Templates"),
        ]
        with patch("makeproject.ui.changelog_dialog.load_changelog", return_value=entries):
            dialog = self.show(ChangelogDialog())
        self.assertIsNone(dialog.findChild(QComboBox))
        self.assertEqual(len(dialog.date_groups), 2)
        self.assertIn(__version__, dialog.version_label.text())
        current = dialog.date_groups[0].releases[0]
        older = dialog.date_groups[1].releases[0]
        self.assertIsNotNone(current.installed_badge)
        self.assertIn("Release history", current.notes_browser.toPlainText())
        self.assertIn("Templates", older.notes_browser.toPlainText())
        self.assertFalse(older.isHidden())
        self.assertIsNotNone(dialog.findChild(QSizeGrip))

    def test_unavailable_history_does_not_crash_dialog(self):
        with patch("makeproject.ui.changelog_dialog.load_changelog", side_effect=OSError("missing")):
            dialog = self.show(ChangelogDialog())
        from PyQt6.QtWidgets import QLabel
        self.assertFalse(dialog.date_groups)
        self.assertTrue(any("not available" in label.text() for label in dialog.findChildren(QLabel)))

    def test_history_marks_installed_version_even_if_newer_notes_exist(self):
        entries = [
            ReleaseNotes("999.0.0", "2026-12-03", "Future release"),
            ReleaseNotes("v" + __version__, "2026-12-02", "Installed release"),
        ]
        with patch("makeproject.ui.changelog_dialog.load_changelog", return_value=entries):
            dialog = self.show(ChangelogDialog())
        self.assertIsNone(dialog.date_groups[0].releases[0].installed_badge)
        self.assertIsNotNone(dialog.date_groups[1].releases[0].installed_badge)
        self.assertEqual(dialog.date_groups[1].releases[0].notes_browser.toPlainText(), "Installed release")

    def test_long_notes_scroll_and_reflow_in_both_themes(self):
        notes = "### Changes\n\n" + "\n".join(f"- Improvement {number}: clearer template editing." for number in range(80))
        for theme in ("dark", "light"):
            with self.subTest(theme=theme):
                APP.setStyleSheet(load_qss(theme, 12))
                dialog = self.show(UpdateDialog("3.0.0", release_notes=notes))
                dialog.resize(460, 420)
                APP.processEvents()
                self.assertGreater(dialog.notes_browser.verticalScrollBar().maximum(), 0)
                self.assertEqual(dialog.notes_browser.horizontalScrollBar().maximum(), 0)
                self.assertTrue(dialog.update_button.isVisible())
                self.assertLess(dialog.notes_browser.geometry().bottom(), dialog.update_button.geometry().top())
                dialog.close()

    def test_markdown_cannot_load_resources_or_execute_html(self):
        browser = ReleaseNotesBrowser()
        self.addCleanup(browser.deleteLater)
        with patch("makeproject.ui.release_notes_view.QDesktopServices.openUrl") as open_url:
            browser.set_notes(
                '<a href="https://example.com/hidden">Raw link</a>\n\n'
                '<img src="file:///private/tmp/secret.png">\n\n'
                '![remote](https://example.com/pixel.png)\n\n'
                '[Explicit link](https://example.com/release)'
            )
            self.assertIsNone(browser.loadResource(QTextDocument.ResourceType.ImageResource, QUrl("file:///etc/passwd")))
            self.assertIsNone(browser.loadResource(QTextDocument.ResourceType.ImageResource, QUrl("https://example.com/pixel.png")))
            self.assertNotIn('href="https://example.com/hidden"', browser.toHtml())
            open_url.assert_not_called()
            for unsafe in ("file:///etc/passwd", "javascript:alert(1)", "data:text/html,hello", "relative/path", "mailto:test@example.com"):
                browser.anchorClicked.emit(QUrl(unsafe))
            open_url.assert_not_called()
            browser.anchorClicked.emit(QUrl("https://example.com/release"))
            open_url.assert_called_once_with(QUrl("https://example.com/release"))


if __name__ == "__main__":
    unittest.main()
