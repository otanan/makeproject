"""Visual file previews preserve template bytes and the surrounding editor state."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import PropertyMock, patch

from PyQt6.QtCore import QEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog

from makeproject import library
from makeproject.template_engine import FileNode
from makeproject.ui.delete_confirmation_dialog import DeleteConfirmationDialog, DeleteFolderConfirmationDialog
from makeproject.ui.panels import FileTemplatesPanel, PreviewPanel
from test_library import StorageTestCase
from test_media_preview import SVG, image_bytes, pdf_bytes


APP = QApplication.instance() or QApplication([])


class MediaPanelTests(StorageTestCase):
    def panel(self, cls=FileTemplatesPanel):
        panel = cls()
        panel.resize(900, 650)
        panel.show()
        if hasattr(panel, "refresh_list"):
            panel.refresh_list(immediate=True)
        APP.processEvents()

        def close():
            for name in ("_refresh_timer", "_search_timer", "_click_timer", "_mouse_clear_timer"):
                timer = getattr(panel, name, None)
                if timer is not None:
                    timer.stop()
            panel.media_preview.clear()
            panel.close()
            panel.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(close)
        return panel

    def assert_empty_editor(self, panel):
        self.assertIs(panel._editor_stack.currentWidget(), panel.editor)
        self.assertFalse(panel.editor.isReadOnly())
        self.assertEqual(panel.editor.toPlainText(), "")
        self.assertEqual(panel.editor._filename, "")
        self.assertIn("Template content", panel.editor._placeholder_text)
        self.assertIsNone(panel.media_preview._kind)
        self.assertIsNone(panel.media_preview._pdf)

    def test_library_previews_svg_png_and_pdf_without_editing_original_bytes(self):
        fixtures = (("drawing.svg", SVG.encode()), ("image.png", image_bytes()), ("paper.pdf", pdf_bytes()))
        for name, data in fixtures:
            library.save_file_template(name, data)
        panel = self.panel()
        for name, data in fixtures:
            with self.subTest(name=name):
                panel._load_template(name)
                self.assertIs(panel._editor_stack.currentWidget(), panel.media_preview)
                self.assertEqual(panel.media_preview.error_message, "")
                self.assertTrue(panel.editor.isReadOnly())
                self.assertEqual(panel.editor.toPlainText(), "")
                self.assertEqual(panel._original_content, data)
                self.assertFalse(panel._has_unsaved_changes)
                with patch.object(library, "save_file_template", wraps=library.save_file_template) as save:
                    panel.save_current_template()
                    panel.save_all_unsaved()
                    save.assert_not_called()
                self.assertEqual((self.files / name).read_bytes(), data)

    def test_switching_from_draft_to_binary_and_back_preserves_unsaved_text(self):
        library.save_file_template("notes.txt", "saved")
        library.save_file_template("drawing.svg", SVG.encode())
        panel = self.panel()
        panel._load_template("notes.txt")
        panel.editor.setPlainText("unsaved changes")
        panel._load_template("drawing.svg")
        self.assertEqual(panel._drafts["notes.txt"], "unsaved changes")
        self.assertNotIn("drawing.svg", panel._drafts)
        panel._load_template("notes.txt")
        self.assertIs(panel._editor_stack.currentWidget(), panel.editor)
        self.assertFalse(panel.editor.isReadOnly())
        self.assertEqual(panel.editor.toPlainText(), "unsaved changes")
        self.assertTrue(panel._has_unsaved_changes)
        self.assertIsNone(panel.media_preview.canvas.svg)
        self.assertEqual(library.get_file_template("notes.txt"), "saved")

    def test_save_all_while_previewing_binary_saves_only_text_drafts(self):
        library.save_file_template("notes.txt", "saved")
        data = pdf_bytes()
        library.save_file_template("paper.pdf", data)
        panel = self.panel()
        panel._load_template("notes.txt")
        panel.editor.setPlainText("new draft")
        panel._load_template("paper.pdf")
        with patch.object(library, "save_file_template", wraps=library.save_file_template) as save:
            panel.save_all_unsaved()
            save.assert_called_once_with("notes.txt", "new draft")
        self.assertEqual((self.files / "paper.pdf").read_bytes(), data)
        self.assertEqual(library.get_file_template("notes.txt"), "new draft")

    def test_invalid_supported_binary_keeps_original_bytes_and_shows_error(self):
        content = b"invalid PNG content"
        library.save_file_template("broken.png", content)
        panel = self.panel()
        panel._load_template("broken.png")
        self.assertIs(panel._editor_stack.currentWidget(), panel.media_preview)
        self.assertTrue(panel.media_preview.error_message)
        panel.save_current_template()
        self.assertEqual((self.files / "broken.png").read_bytes(), content)

    def test_ascii_image_formats_are_visual_and_preserve_source_bytes(self):
        # A PBM is valid UTF-8 but should behave like every other image template.
        content = b"P1\n2 2\n0 1\n1 0\n"
        library.save_file_template("diagram.pbm", content)
        panel = self.panel()
        panel._load_template("diagram.pbm")
        self.assertIsInstance(library.get_file_template("diagram.pbm"), bytes)
        self.assertIs(panel._editor_stack.currentWidget(), panel.media_preview)
        self.assertFalse(panel.media_preview.canvas.image.isNull())
        self.assertEqual(panel.media_preview.error_message, "")
        self.assertTrue(panel.editor.isReadOnly())
        with patch.object(library, "save_file_template", wraps=library.save_file_template) as save:
            panel.save_current_template()
            save.assert_not_called()
        self.assertEqual((self.files / "diagram.pbm").read_bytes(), content)

    def test_unsupported_binary_uses_read_only_placeholder_and_clears_visual(self):
        library.save_file_template("drawing.svg", SVG.encode())
        library.save_file_template("archive.zip", b"PK\x00\x01")
        panel = self.panel()
        panel._load_template("drawing.svg")
        panel._load_template("archive.zip")
        self.assertIs(panel._editor_stack.currentWidget(), panel.editor)
        self.assertTrue(panel.editor.isReadOnly())
        self.assertIn("Binary file", panel.editor._placeholder_text)
        self.assertIsNone(panel.media_preview.canvas.svg)

    def test_new_and_clear_operations_release_media_and_restore_editable_text(self):
        library.save_file_template("paper.pdf", pdf_bytes())
        panel = self.panel()
        for operation in (panel._create_new_template, panel.clear_current_template_state, panel.clear_all_state):
            with self.subTest(operation=operation.__name__):
                panel._load_template("paper.pdf")
                operation()
                self.assert_empty_editor(panel)

    def test_restoring_text_state_replaces_the_visual_preview(self):
        library.save_file_template("image.png", image_bytes())
        library.save_file_template("notes.txt", "saved")
        panel = self.panel()
        panel._load_template("image.png")
        panel.set_current_template_state("notes.txt", "saved", "restored draft")
        self.assertIs(panel._editor_stack.currentWidget(), panel.editor)
        self.assertFalse(panel.editor.isReadOnly())
        self.assertEqual(panel.editor.toPlainText(), "restored draft")
        self.assertEqual(panel.editor._filename, "notes.txt")
        self.assertIsNone(panel.media_preview._kind)

    def test_deleting_selected_binary_resets_editor_with_and_without_animation(self):
        for animate in (False, True):
            with self.subTest(animate=animate):
                library.save_file_template("image.png", image_bytes())
                panel = self.panel()
                panel._load_template("image.png")
                panel.refresh_list(immediate=True)
                if not animate:
                    panel.template_list.clear()
                with patch.object(DeleteConfirmationDialog, "exec", return_value=QDialog.DialogCode.Accepted), patch.object(
                    DeleteConfirmationDialog, "choice", new_callable=PropertyMock,
                    return_value=DeleteConfirmationDialog.Choice.DELETE,
                ):
                    panel._delete_template("image.png")
                if animate:
                    QTest.qWait(260)
                self.assertFalse((self.files / "image.png").exists())
                self.assert_empty_editor(panel)

    def test_deleting_folder_containing_selected_binary_releases_preview(self):
        library.save_file_template("figures/drawing.svg", SVG.encode())
        panel = self.panel()
        panel._load_template("figures/drawing.svg")
        with patch.object(DeleteFolderConfirmationDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel._delete_folder("figures")
        self.assertFalse((self.files / "figures").exists())
        self.assert_empty_editor(panel)

    def test_generated_tree_previews_svg_text_and_pdf_bytes(self):
        panel = self.panel(PreviewPanel)
        root = FileNode("", is_folder=True, children=[
            FileNode("drawing.svg", content=SVG),
            FileNode("paper.pdf", content=pdf_bytes()),
            FileNode("notes.txt", content="plain text"),
        ])
        panel.update_tree(root)
        for name in ("drawing.svg", "paper.pdf"):
            with self.subTest(name=name):
                panel.tree.setCurrentItem(panel._find_item_by_path(name))
                self.assertIs(panel._content_stack.currentWidget(), panel.media_preview)
                self.assertEqual(panel.media_preview.error_message, "")
                if name.endswith(".pdf"):
                    self.assertEqual(panel.media_preview.page_count, 2)
        panel.tree.setCurrentItem(panel._find_item_by_path("notes.txt"))
        self.assertIs(panel._content_stack.currentWidget(), panel.content_view)
        self.assertEqual(panel.content_view.toPlainText(), "plain text")
        self.assertTrue(panel.content_view.isReadOnly())
        self.assertIsNone(panel.media_preview._pdf)

    def test_unchanged_generated_preview_keeps_page_and_zoom(self):
        panel = self.panel(PreviewPanel)
        root = FileNode("", is_folder=True, children=[FileNode("paper.pdf", content=pdf_bytes())])
        panel.update_tree(root)
        panel.tree.setCurrentItem(panel._find_item_by_path("paper.pdf"))
        panel.media_preview.set_page(1)
        panel.media_preview.zoom_by(1.25)
        zoom = panel.media_preview._zoom
        panel.update_tree(root)
        self.assertEqual(panel.media_preview.page_index, 1)
        self.assertEqual(panel.media_preview._zoom, zoom)

    def test_changed_generated_svg_refreshes_visual_without_rebuilding_tree(self):
        panel = self.panel(PreviewPanel)
        node = FileNode("drawing.svg", content=SVG)
        root = FileNode("", is_folder=True, children=[node])
        panel.update_tree(root)
        item = panel._find_item_by_path("drawing.svg")
        panel.tree.setCurrentItem(item)
        node.content = SVG.replace('width="100"', 'width="200"')
        panel.update_tree(root)
        self.assertIs(panel.tree.currentItem(), item)
        self.assertEqual(panel.media_preview._natural_size.width(), 200)

    def test_selecting_folder_or_clearing_generated_tree_releases_visual(self):
        panel = self.panel(PreviewPanel)
        root = FileNode("", is_folder=True, children=[FileNode("figures", is_folder=True, children=[
            FileNode("drawing.svg", content=SVG),
        ])])
        panel.update_tree(root)
        panel.tree.setCurrentItem(panel._find_item_by_path("figures/drawing.svg"))
        panel.tree.setCurrentItem(panel._find_item_by_path("figures"))
        self.assertIs(panel._content_stack.currentWidget(), panel.content_view)
        self.assertIsNone(panel.media_preview.canvas.svg)
        panel.tree.setCurrentItem(panel._find_item_by_path("figures/drawing.svg"))
        panel.update_tree(None)
        self.assertIs(panel._content_stack.currentWidget(), panel.content_view)
        self.assertIsNone(panel.media_preview.canvas.svg)
        self.assertEqual(panel.content_view.toPlainText(), "")
