"""Preview diagnostic links remain safe, accessible and tied to current status."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject.diagnostics import SourceLocation
from makeproject.styles import theme_colors
from makeproject.template_engine import FileNode
from makeproject.ui.panels import PreviewPanel
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class DiagnosticLinkTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()
        self.panel = PreviewPanel()
        self.panel.resize(640, 500)
        self.panel.show()
        self.panel.activateWindow()
        APP.setActiveWindow(self.panel)
        self.root = FileNode("", is_folder=True, children=[FileNode("out.txt", content="ok")])
        self.panel.update_tree(self.root)
        APP.processEvents()
        self.addCleanup(self.close_panel)

    def close_panel(self):
        self.panel.close()
        self.panel.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_html_in_error_and_template_name_is_literal_and_only_internal_link_exists(self):
        name = 'nested/<b>& "template".txt'
        location = SourceLocation("file_template", name, 4)
        message = f'Python token error: <a href="https://example.com">bad</a> (template "{name}", line 4)'
        self.panel.update_tree(self.root, message, status_location=location)
        label = self.panel.status_label
        self.assertEqual(label.text().count('href="'), 1)
        self.assertIn('href="makeproject-source"', label.text())
        self.assertIn("&lt;a href=&quot;https://example.com&quot;&gt;", label.text())
        document = QTextDocument()
        document.setHtml(label.text())
        self.assertEqual(document.toPlainText(), message)
        self.assertEqual(label.accessibleName(), message)
        self.assertEqual(label.toolTip(), f"Open {name} at line 4")
        self.assertFalse(label.openExternalLinks())
        received = []
        self.panel.source_requested.connect(received.append)
        label.linkActivated.emit("https://example.com")
        self.assertEqual(received, [])
        label.linkActivated.emit("makeproject-source")
        self.assertEqual(received, [location])

    def test_mouse_and_keyboard_activate_the_source_without_opening_an_external_url(self):
        location = SourceLocation("file_template", "preamble/base.cls", 1)
        self.panel.update_tree(self.root, "Open source", status_location=location)
        APP.processEvents()
        label = self.panel.status_label
        received = []
        self.panel.source_requested.connect(received.append)
        with patch("makeproject.ui.panels.QDesktopServices.openUrl") as external:
            point = QPoint(label.width() - 8, label.height() // 2)
            QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual(received, [location])
            label.clearFocus()
            label.setFocus(Qt.FocusReason.TabFocusReason)
            for key, modifiers in ((Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier),
                                   (Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier),
                                   (Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)):
                QTest.keyClick(label, key, modifiers)
            self.assertEqual(received, [location] * 4)
            external.assert_not_called()

    def test_success_and_unlocated_errors_remove_old_link_including_same_tree_fast_path(self):
        location = SourceLocation("file_template", "preamble/base.cls", 2)
        received = []
        self.panel.source_requested.connect(received.append)
        self.panel.update_tree(self.root, "Error (line 2)", status_location=location)
        self.panel.update_tree(self.root)
        self.assertEqual(self.panel.status_label.text(), "1 file")
        self.assertEqual(self.panel.status_label.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(self.panel.status_label.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(self.panel.status_label.toolTip(), "")
        self.panel.status_label.linkActivated.emit("makeproject-source")
        self.assertEqual(received, [])

        self.panel.update_tree(self.root, "Error (line 2)", status_location=location)
        self.panel.update_tree(None, "Unlocated <error>")
        self.assertEqual(self.panel.status_label.text(), "Unlocated <error>")
        self.assertEqual(self.panel.status_label.textFormat(), Qt.TextFormat.PlainText)
        self.panel.status_label.linkActivated.emit("makeproject-source")
        self.assertEqual(received, [])

    def test_replaced_warning_uses_new_source_while_reusing_tree_items(self):
        first = SourceLocation("project_yaml", None, 3)
        second = SourceLocation("project_yaml", None, 7)
        row = self.panel.tree.topLevelItem(0)
        received = []
        self.panel.source_requested.connect(received.append)
        self.panel.update_tree(self.root, "Missing template (line 3)", "warning", first)
        self.panel.update_tree(self.root, "Missing template (line 7)", "warning", second)
        self.assertIs(self.panel.tree.topLevelItem(0), row)
        self.panel.status_label.linkActivated.emit("makeproject-source")
        self.assertEqual(received, [second])
        self.assertEqual(self.panel.status_label.toolTip(), "Open Project YAML at line 7")
        self.panel.update_tree(None)
        self.panel.status_label.linkActivated.emit("makeproject-source")
        self.assertEqual(received, [second])

    def test_link_color_tracks_appearance_without_losing_its_source(self):
        location = SourceLocation("project_template", "Nested/Proposal", 12)
        received = []
        self.panel.source_requested.connect(received.append)
        for kind in ("error", "warning"):
            self.panel.update_tree(self.root, "Problem (line 12)", kind, location)
            for dark in (False, True):
                with self.subTest(kind=kind, dark=dark):
                    self.panel.set_dark_mode(dark)
                    self.assertIn(f'color: {theme_colors(dark)[kind]}', self.panel.status_label.text())
                    self.panel.status_label.linkActivated.emit("makeproject-source")
                    self.assertEqual(received[-1], location)


if __name__ == "__main__":
    import unittest
    unittest.main()
