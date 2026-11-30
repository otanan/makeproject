"""The refined workspace keeps its resize, appearance and generation workflows."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog

from makeproject import library
from makeproject.template_engine import FileNode
from makeproject.ui.window import MakeProjectWindow
from makeproject.ui.tree_rows import tree_row_height
from test_library import StorageTestCase
from test_preview import drain_until


APP = QApplication.instance() or QApplication([])


class QuietWindowTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()
        for name in ("cleanup_updates", "get_app_path"):
            patcher = patch(f"makeproject.ui.window.{name}", return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window = MakeProjectWindow()
        self.window.resize(1600, 1000)
        self.window.show()
        self.window.activateWindow()
        APP.setActiveWindow(self.window)
        APP.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window._force_quit = True
        self.window.close()
        self.window._preview_controller._thread.join(2)
        if self.window._generation_job is not None:
            self.window._generation_job._thread.join(2)
        self.window.deleteLater()
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def splitters(self):
        return {
            "splitter_main": self.window._main_splitter,
            "splitter_center": self.window._center_splitter,
            "splitter_inspector": self.window._inspector_splitter,
            "splitter_preview": self.window.preview_panel.splitter,
            "splitter_file_templates": self.window.file_templates_panel.splitter,
            "splitter_custom_tokens": self.window.custom_tokens_panel.splitter,
        }

    def drag_handle(self, splitter, distance):
        handle = splitter.handle(1)
        start = handle.rect().center()
        offset = QPoint(distance, 0) if splitter.orientation() == Qt.Orientation.Horizontal else QPoint(0, distance)
        QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(handle, start + offset)
        QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=start + offset)
        APP.processEvents()

    def test_all_splitter_handles_resize_and_sidebar_exceeds_old_width_limit(self):
        for name, splitter in self.splitters().items():
            with self.subTest(splitter=name):
                self.window.bottom_tabs._on_button_clicked(1 if name == "splitter_custom_tokens" else 0)
                APP.processEvents()
                before = splitter.sizes()[0]
                self.drag_handle(splitter, 130 if name == "splitter_main" else 60)
                after = splitter.sizes()[0]
                self.assertGreater(after, before + 20)
                if name == "splitter_main":
                    self.assertGreater(self.window.project_templates_panel.width(), 300)
                self.assertTrue(all(size > 0 for size in splitter.sizes()))

    def test_six_splitters_restore_persisted_sizes_after_changes(self):
        splitters = self.splitters()
        for name, splitter in splitters.items():
            self.window.bottom_tabs._on_button_clicked(1 if name == "splitter_custom_tokens" else 0)
            APP.processEvents()
            sizes = splitter.sizes()
            sizes[0] += 35
            sizes[1] -= 35
            splitter.setSizes(sizes)
        self.window._save_splitter_states()
        expected_states = {name: bytes(splitter.saveState()) for name, splitter in splitters.items()}
        preferences = library.load_preferences()
        self.assertTrue(all(preferences.get(name) for name in splitters))
        for splitter in splitters.values():
            sizes = splitter.sizes()
            sizes[0] = max(1, sizes[0] - 70)
            sizes[1] += 70
            splitter.setSizes(sizes)
        self.window._restore_splitter_states()
        for name, splitter in splitters.items():
            with self.subTest(splitter=name):
                self.assertEqual(bytes(splitter.saveState()), expected_states[name])
                self.assertTrue(all(size > 0 for size in splitter.sizes()))

    def test_view_appearance_action_and_settings_cancel_restore_mode_and_preference(self):
        original = self.window._dark_mode
        self.window.dark_mode_action.trigger()
        self.assertEqual(self.window._dark_mode, not original)
        self.assertEqual(library.get_preference("dark_mode"), not original)
        self.assertEqual(self.window.dark_mode_action.isChecked(), not original)
        before_settings = self.window._dark_mode

        def cancel_after_preview(dialog):
            mode = "light" if before_settings else "dark"
            dialog._appearance_combo.setCurrentIndex(dialog._appearance_combo.findData(mode))
            self.assertEqual(self.window._dark_mode, not before_settings)
            self.assertEqual(library.get_preference("dark_mode"), not before_settings)
            return QDialog.DialogCode.Rejected

        with patch("makeproject.ui.window.TemplatePathsDialog.exec", new=cancel_after_preview):
            self.window._configure_template_locations()
        self.assertEqual(self.window._dark_mode, before_settings)
        self.assertEqual(library.get_preference("dark_mode"), before_settings)
        self.assertEqual(self.window.dark_mode_action.isChecked(), before_settings)

    def test_toolbar_generate_retains_generation_progress_and_footer_feedback(self):
        self.assertTrue(self.window.title_bar.isAncestorOf(self.window.generate_btn))
        self.window.details_panel.title_input.setText("Demo")
        self.window.yaml_editor.setPlainText('- file: "notes.txt"\n  content: "Hello"')
        output = self.base / "generated"
        output.mkdir()
        with patch("makeproject.ui.window.QFileDialog.getExistingDirectory", return_value=str(output)), \
             patch("makeproject.ui.window.QDesktopServices.openUrl"):
            QTest.mouseClick(self.window.generate_btn, Qt.MouseButton.LeftButton)
            self.assertFalse(self.window.generate_btn.isEnabled())
            self.assertTrue(self.window.cancel_generation_btn.isVisible())
            self.assertTrue(self.window.progress_bar.isVisible())
            self.assertIn("Generating", self.window.status_label.text())
            drain_until(lambda: self.window._generation_job is None)
        self.assertEqual((output / "notes.txt").read_text(), "Hello")
        self.assertTrue(self.window.generate_btn.isEnabled())
        self.assertFalse(self.window.cancel_generation_btn.isVisible())
        self.assertFalse(self.window.progress_bar.isVisible())
        self.assertTrue(self.window.status_label.text())
        self.assertEqual(self.window.status_label.toolTip(), self.window.status_label.text())
        self.window._clear_status()
        self.assertIn(self.window.status_label.text(), ("All changes saved", "Unsaved changes"))

    def test_generated_file_count_keeps_visible_space_and_long_errors_wrap(self):
        self.window._preview_timer.stop()
        self.window._preview_revision += 1
        panel = self.window.preview_panel
        panel.update_tree(FileNode("", is_folder=True, children=[
            FileNode(f"file-{index}.txt", content="text") for index in range(5)
        ]))
        APP.processEvents()
        self.assertEqual(panel.status_label.text(), "5 files")
        self.assertGreaterEqual(panel.status_label.width(), panel.status_label.fontMetrics().horizontalAdvance("5 files"))
        window_width = self.window.width()
        panel._set_status('Missing file template "a/long/folder/path/presentation.typ" (line 12)', "warning")
        APP.processEvents()
        self.assertEqual(self.window.width(), window_width)
        self.assertGreater(panel.status_label.width(), 0)
        self.assertLess(panel.status_label.width(), panel.width())

    def test_deleting_last_selected_project_clears_toolbar_and_footer_context(self):
        library.save_project_template("Talk", "[]")
        self.window._load_project_template("Talk")
        self.window.details_panel.title_input.clear()
        self.window._clear_status()
        self.assertEqual(self.window.title_bar.context_label.text(), "/ Talk")
        self.assertEqual(self.window.yaml_filename_label.text(), "Talk.yaml")
        self.window._redo_delete_project_template("Talk", was_current=True, prev_name="")
        self.assertEqual(self.window.title_bar.context_label.text(), "")
        self.assertEqual(self.window.yaml_filename_label.text(), "")
        self.assertEqual(self.window.workspace_path_label.text(), "")
        self.assertEqual(self.window.yaml_editor.toPlainText(), "")
        self.assertEqual(self.window.status_label.text(), "All changes saved")

    def test_preview_row_geometry_tracks_live_ui_font_size(self):
        self.window._preview_timer.stop()
        self.window._preview_revision += 1
        panel = self.window.preview_panel
        panel.update_tree(FileNode("", is_folder=True, children=[FileNode("notes.txt", content="Text")]))
        item = panel.tree.topLevelItem(0)
        APP.processEvents()
        before = panel.tree.visualItemRect(item).height()
        self.window._apply_ui_font_size(24)
        APP.processEvents()
        after = panel.tree.visualItemRect(item).height()
        self.assertGreater(after, before)
        self.assertEqual(after, tree_row_height(panel.tree.fontMetrics()))
