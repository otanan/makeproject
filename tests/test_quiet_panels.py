"""Quiet panel layout keeps resizing, naming context and field focus intact."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtWidgets import QApplication

from makeproject import library
from makeproject.template_engine import FileNode
from makeproject.ui.panels import CustomTokensPanel, DetailsPanel, FileTemplatesPanel, PreviewPanel
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class QuietPanelTests(StorageTestCase):
    def panel(self, panel_type, width=900, height=600):
        panel = panel_type()
        panel.resize(width, height)
        panel.show()
        panel.activateWindow()
        APP.setActiveWindow(panel)
        APP.processEvents()

        def cleanup():
            panel.close()
            panel.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(cleanup)
        return panel

    def test_file_and_token_splitters_resize_without_collapsing_and_restore(self):
        for panel_type in (FileTemplatesPanel, CustomTokensPanel):
            with self.subTest(panel=panel_type.__name__):
                panel = self.panel(panel_type)
                splitter = panel.splitter
                splitter.setSizes([220, 620])
                first = splitter.sizes()[0]
                splitter.moveSplitter(410, 1)
                APP.processEvents()
                self.assertGreater(splitter.sizes()[0], first + 100)
                saved = splitter.saveState()
                wanted = splitter.sizes()
                splitter.setSizes([0, 900])
                self.assertGreater(splitter.sizes()[0], 0)
                self.assertGreater(splitter.sizes()[1], 0)
                self.assertTrue(splitter.restoreState(saved))
                self.assertEqual(splitter.sizes(), wanted)

    def test_preview_resize_preserves_selected_content_and_media_header(self):
        panel = self.panel(PreviewPanel, 500, 700)
        root = FileNode("", is_folder=True, children=[
            FileNode("notes.txt", content="Notes"),
            FileNode("logo.svg", content='<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"/>'),
        ])
        panel.update_tree(root)
        panel.tree.setCurrentItem(panel._find_item_by_path("notes.txt"))
        self.assertEqual(panel.content_name_label.text(), "notes.txt")
        panel.splitter.setSizes([420, 180])
        panel.splitter.moveSplitter(200, 1)
        APP.processEvents()
        self.assertEqual(panel.content_view.toPlainText(), "Notes")
        self.assertLess(panel.splitter.sizes()[0], 300)
        panel.tree.setCurrentItem(panel._find_item_by_path("logo.svg"))
        self.assertEqual(panel.content_name_label.text(), "logo.svg")
        self.assertIs(panel._content_stack.currentWidget(), panel.media_preview)
        panel.splitter.setSizes([0, 700])
        self.assertGreater(panel.splitter.sizes()[0], 0)
        self.assertGreater(panel.splitter.sizes()[1], 0)

    def test_file_header_tracks_text_media_rename_and_clearing(self):
        library.save_file_template("notes.txt", "Notes")
        library.save_file_template("logo.svg", '<svg xmlns="http://www.w3.org/2000/svg"/>')
        panel = self.panel(FileTemplatesPanel)
        panel._load_template("notes.txt")
        self.assertEqual(panel.editor_header.text(), "notes.txt")
        panel._load_template("logo.svg")
        self.assertEqual(panel.editor_header.text(), "logo.svg")
        panel._remap_template_state("logo.svg", "assets/icon.svg")
        self.assertEqual(panel.editor_header.text(), "icon.svg")
        self.assertEqual(panel.editor_header.toolTip(), "assets/icon.svg")
        panel.clear_current_template_state()
        self.assertEqual(panel.editor_header.text(), "File template")

    def test_inline_details_stay_aligned_and_preserve_typing_on_metadata_update(self):
        panel = self.panel(DetailsPanel, 340, 300)
        panel.set_custom_fields([{"token": "venue", "label": "Venue"}], animate=False)
        field = panel._custom_fields["venue"]
        editor = field["widget"]
        editor.setText("Conference")
        editor.setCursorPosition(4)
        editor.setFocus()
        APP.processEvents()
        origin = lambda widget: widget.mapTo(panel, QPoint(0, 0))
        self.assertEqual(origin(editor).x(), origin(panel.title_input).x())
        self.assertLess(origin(field["label"]).x(), origin(editor).x())
        self.assertAlmostEqual(origin(field["label"]).y(), origin(editor).y(), delta=8)
        panel.set_custom_fields([
            {"token": "venue", "label": "Conference venue"},
            {"token": "date", "label": "Talk date"},
        ], animate=False)
        APP.processEvents()
        self.assertIs(panel._custom_fields["venue"]["widget"], editor)
        self.assertTrue(editor.hasFocus())
        self.assertEqual(editor.cursorPosition(), 4)
        self.assertEqual(editor.text(), "Conference")
        self.assertEqual(origin(editor).x(), origin(panel.title_input).x())
