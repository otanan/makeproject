"""Verify the continuous history's navigation, filtering and resize behavior."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject import __version__
from makeproject.changelog import ReleaseNotes
from makeproject.styles import get_ui_font, load_qss
from makeproject.ui.changelog_dialog import ChangelogDialog


APP = QApplication.instance() or QApplication([])
ENTRIES = [
    ReleaseNotes(__version__, "2026-12-02", "### Added\n\n- Search releases.\n- Clear date headings."),
    ReleaseNotes("2.7.5", "2026-12-02", "### Fixed\n\n- Folder dragging.\n" + "\n".join(
        f"- Long note {index}: templates remain readable after a narrow resize." for index in range(18))),
    ReleaseNotes("2.7.3", "2026-12-01", "### Fixed\n\n- Connected folder guides."),
    ReleaseNotes("2.7.0", "2026-11-30", "### Improved\n\n- Quiet refinement."),
]


class ChangelogTimelineTests(unittest.TestCase):
    def setUp(self):
        self.old_style = APP.styleSheet()
        self.old_font = APP.font()
        self.addCleanup(APP.setFont, self.old_font)
        APP.setFont(get_ui_font(12))
        APP.setStyleSheet(load_qss("dark", 12))
        self.addCleanup(APP.setStyleSheet, self.old_style)
        font_setting = patch("makeproject.ui.changelog_dialog.library.get_ui_font_size", return_value=12)
        font_setting.start()
        self.addCleanup(font_setting.stop)
        with patch("makeproject.ui.changelog_dialog.load_changelog", return_value=ENTRIES):
            self.dialog = ChangelogDialog()
        self.dialog.show()
        self.dialog.activateWindow()
        self.settle()
        self.addCleanup(self.close_dialog)

    def close_dialog(self):
        self.dialog.close()
        self.dialog.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def settle(self):
        for _ in range(3):
            APP.processEvents()
        QTest.qWait(20)
        APP.processEvents()

    def visible_entries(self):
        return [entry for group in self.dialog.date_groups if not group.isHidden()
                for entry in group.releases if not entry.isHidden()]

    def test_search_matches_notes_versions_and_dates_without_losing_history(self):
        for query, versions in (
            ("folder", ["2.7.5", "2.7.3"]),
            ("2.7.0", ["2.7.0"]),
            ("December 2", [__version__, "2.7.5"]),
            ("2026-12-01", ["2.7.3"]),
            ("nothing matches this", []),
            ("", [item.version for item in ENTRIES]),
        ):
            with self.subTest(query=query):
                self.dialog.search_field.setText(query)
                self.settle()
                self.assertEqual([item.release.version for item in self.visible_entries()], versions)
                for group in self.dialog.date_groups:
                    self.assertEqual(group.isHidden(), group.button.isHidden())
        self.assertIn("4 releases", self.dialog.status_label.text())

    def test_date_jump_scrolls_the_single_history_and_preserves_search(self):
        target = self.dialog.date_groups[1]
        target.button.click()
        self.settle()
        bar = self.dialog.scroll_area.verticalScrollBar()
        self.assertGreater(bar.value(), 0)
        # A short last section may stop at the scrollbar maximum.
        y = target.mapTo(self.dialog.scroll_area.viewport(), QPoint(0, 0)).y()
        self.assertTrue(abs(y) < 45 or bar.value() == bar.maximum())
        self.dialog.search_field.setText("folder")
        self.settle()
        target.button.click()
        self.assertEqual(self.dialog.search_field.text(), "folder")

    def test_note_bodies_reflow_without_inner_scrollbars_or_clipping(self):
        first = self.dialog.date_groups[0].releases[1].notes_browser
        self.dialog.resize(800, 700)
        self.settle()
        wide_height = first.height()
        self.dialog.resize(440, 460)
        self.settle()
        self.assertGreater(first.height(), wide_height)
        self.assertGreater(self.dialog.scroll_area.verticalScrollBar().maximum(), 0)
        self.assertEqual(self.dialog.scroll_area.horizontalScrollBar().maximum(), 0)
        for entry in self.visible_entries():
            notes = entry.notes_browser
            self.assertEqual(notes.verticalScrollBar().maximum(), 0)
            self.assertEqual(notes.horizontalScrollBar().maximum(), 0)
        self.assertTrue(self.dialog.close_button.isVisible())

    def test_escape_clears_search_before_dismissing_and_find_focuses_search(self):
        self.dialog.search_field.setText("folder")
        self.dialog.search_field.setFocus()
        self.settle()
        QTest.keyClick(self.dialog.search_field, Qt.Key.Key_Escape)
        self.settle()
        self.assertTrue(self.dialog.isVisible())
        self.assertEqual(self.dialog.search_field.text(), "")
        self.dialog.close_button.setFocus()
        QTest.keyClick(self.dialog, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.settle()
        self.assertTrue(self.dialog.search_field.hasFocus())
        QTest.keyClick(self.dialog.search_field, Qt.Key.Key_Escape)
        self.assertFalse(self.dialog.isVisible())

    def test_theme_change_keeps_search_and_scroll_position(self):
        self.dialog.search_field.setText("folder")
        self.settle()
        bar = self.dialog.scroll_area.verticalScrollBar()
        bar.setValue(min(150, bar.maximum()))
        prior = bar.value()
        APP.setStyleSheet(load_qss("light", 12))
        self.settle()
        self.assertEqual(self.dialog.search_field.text(), "folder")
        self.assertEqual([item.release.version for item in self.visible_entries()], ["2.7.5", "2.7.3"])
        self.assertAlmostEqual(bar.value(), prior, delta=5)

    def test_font_preference_updates_open_history_and_reflows_notes(self):
        initial = self.dialog.heading_label.font().pixelSize()
        APP.setFont(get_ui_font(20))
        APP.setStyleSheet(load_qss("dark", 20))
        self.settle()
        self.assertGreater(self.dialog.heading_label.font().pixelSize(), initial)
        self.assertEqual(self.dialog.scroll_area.horizontalScrollBar().maximum(), 0)
        notes = self.dialog.date_groups[0].releases[1].notes_browser
        self.assertEqual(notes.verticalScrollBar().maximum(), 0)

    def test_long_history_does_not_crowd_out_notes_and_old_dates_remain_findable(self):
        entries = [ReleaseNotes(f"1.{150 - index}.0", (date(2026, 12, 2) - timedelta(days=index)).isoformat(),
                                f"### Improved\n\n- Release change {index}.") for index in range(120)]
        with patch("makeproject.ui.changelog_dialog.load_changelog", return_value=entries):
            dialog = ChangelogDialog()
        try:
            dialog.resize(440, 460)
            dialog.show()
            self.settle()
            self.assertEqual(len(dialog.date_groups), 120)
            self.assertLessEqual(sum(not group.button.isHidden() for group in dialog.date_groups), 4)
            self.assertGreater(dialog.scroll_area.viewport().height(), 150)
            dialog.search_field.setText(entries[-1].date)
            self.settle()
            self.assertTrue(dialog.date_groups[-1].button.isVisible())
            self.assertTrue(dialog.date_groups[-1].isVisible())
        finally:
            dialog.close()
            dialog.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_return_keeps_search_open_and_space_scrolls_the_history(self):
        self.dialog.search_field.setText("folder")
        QTest.keyClick(self.dialog.search_field, Qt.Key.Key_Return)
        self.settle()
        self.assertTrue(self.dialog.isVisible())
        notes = self.dialog.date_groups[0].releases[1].notes_browser
        notes.setFocus()
        bar = self.dialog.scroll_area.verticalScrollBar()
        bar.setValue(0)
        QTest.keyClick(notes, Qt.Key.Key_Space)
        self.settle()
        self.assertGreater(bar.value(), 0)

    def test_long_code_examples_wrap_inside_the_history(self):
        entries = [ReleaseNotes(__version__, "2026-12-02", "### Example\n\n```python\n" +
                                "print('example') " * 45 + "\n```\n")]
        with patch("makeproject.ui.changelog_dialog.load_changelog", return_value=entries):
            dialog = ChangelogDialog()
        try:
            dialog.resize(440, 460)
            dialog.show()
            self.settle()
            notes = dialog.date_groups[0].releases[0].notes_browser
            self.assertEqual(notes.horizontalScrollBar().maximum(), 0)
            self.assertLessEqual(notes.document().size().width(), notes.viewport().width() + 1)
            self.assertIn("print('example')", notes.toPlainText())
        finally:
            dialog.close()
            dialog.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
