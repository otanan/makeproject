"""System appearance follows native notifications without losing explicit choices."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QApplication, QDialog

from makeproject import appearance, library
from makeproject.styles import theme_colors
from makeproject.ui.window import MakeProjectWindow
from test_library import StorageTestCase


APP = QApplication.instance() or QApplication([])


class AppearanceTests(StorageTestCase):
    def setUp(self):
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        super().setUp()
        self.scheme = Qt.ColorScheme.Light
        for name in ("cleanup_updates", "get_app_path"):
            patcher = patch(f"makeproject.ui.window.{name}", return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("makeproject.appearance.system_color_scheme", side_effect=lambda: self.scheme)
        patcher.start()
        self.addCleanup(patcher.stop)

    def window(self, preferences=None):
        if preferences is not None:
            library.save_preferences(preferences)
        window = MakeProjectWindow()
        self.addCleanup(self.close_window, window)
        return window

    def close_window(self, window):
        window._force_quit = True
        window.close()
        window._preview_controller._thread.join(2)
        window.deleteLater()
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def change_system_scheme(self, scheme):
        self.scheme = scheme
        APP.styleHints().colorSchemeChanged.emit(scheme)
        APP.processEvents()

    def test_existing_light_and_dark_preferences_survive_upgrade(self):
        for old_dark_mode in (False, True):
            with self.subTest(dark_mode=old_dark_mode):
                library.save_preferences({"dark_mode": old_dark_mode})
                expected_mode = "dark" if old_dark_mode else "light"
                self.assertEqual(appearance.load_appearance_mode(), expected_mode)
                self.assertEqual(appearance.resolve_dark_mode(expected_mode), old_dark_mode)

    def test_first_launch_uses_system_and_live_notifications_refresh_all_editors(self):
        window = self.window({})
        self.assertEqual(window._appearance_mode, "system")
        self.assertFalse(window._dark_mode)
        self.change_system_scheme(Qt.ColorScheme.Dark)
        self.assertTrue(window._dark_mode)
        self.assertTrue(window.dark_mode_action.isChecked())
        for editor in (window.yaml_editor, window.file_templates_panel.editor, window.preview_panel.content_view):
            self.assertTrue(editor._dark_mode)
        self.assertIn(theme_colors(True)["background"], APP.styleSheet())
        self.change_system_scheme(Qt.ColorScheme.Light)
        self.assertFalse(window._dark_mode)
        self.assertFalse(window.dark_mode_action.isChecked())
        self.assertEqual(window._appearance_mode, "system")

    def test_explicit_appearance_ignores_system_changes_and_view_action_remains_explicit(self):
        window = self.window({"appearance_mode": "light", "dark_mode": True})
        self.change_system_scheme(Qt.ColorScheme.Dark)
        self.assertFalse(window._dark_mode)
        window.dark_mode_action.trigger()
        self.assertTrue(window._dark_mode)
        self.assertEqual(library.get_preference("appearance_mode"), "dark")
        self.change_system_scheme(Qt.ColorScheme.Light)
        self.assertTrue(window._dark_mode)

    def test_settings_saves_system_even_when_resolved_color_stays_the_same(self):
        window = self.window({"appearance_mode": "light", "dark_mode": False})

        def accept_system(dialog):
            self.assertEqual([dialog._appearance_combo.itemText(i) for i in range(3)], ["System", "Light", "Dark"])
            dialog._appearance_combo.setCurrentIndex(dialog._appearance_combo.findData("system"))
            self.assertFalse(window._dark_mode)
            self.assertTrue(dialog.appearance_mode_was_changed())
            return QDialog.DialogCode.Accepted

        with patch("makeproject.ui.window.TemplatePathsDialog.exec", new=accept_system):
            window._configure_template_locations()
        self.assertEqual(library.get_preference("appearance_mode"), "system")
        self.assertEqual(appearance.load_appearance_mode(), "system")
        self.change_system_scheme(Qt.ColorScheme.Dark)
        self.assertTrue(window._dark_mode)

    def test_cancel_restores_system_policy_using_current_os_color(self):
        window = self.window({"appearance_mode": "system", "dark_mode": False})

        def cancel_after_os_change(dialog):
            dialog._appearance_combo.setCurrentIndex(dialog._appearance_combo.findData("dark"))
            self.change_system_scheme(Qt.ColorScheme.Dark)
            dialog._appearance_combo.setCurrentIndex(dialog._appearance_combo.findData("light"))
            self.assertFalse(window._dark_mode)
            return QDialog.DialogCode.Rejected

        with patch("makeproject.ui.window.TemplatePathsDialog.exec", new=cancel_after_os_change):
            window._configure_template_locations()
        self.assertEqual(window._appearance_mode, "system")
        self.assertTrue(window._dark_mode)
        self.assertEqual(library.get_preference("appearance_mode"), "system")
        self.change_system_scheme(Qt.ColorScheme.Light)
        self.assertFalse(window._dark_mode)

    def test_system_changes_update_open_settings_without_losing_font_preview(self):
        window = self.window({"appearance_mode": "system", "ui_font_size": 12})

        def cancel_after_live_preview(dialog):
            dialog._ui_font_size_spinbox.setValue(18)
            window_font = window.yaml_filename_label.font().pixelSize()
            self.change_system_scheme(Qt.ColorScheme.Dark)
            self.assertTrue(dialog._python_preamble_editor._dark_mode)
            self.assertEqual(dialog.appearance_mode(), "system")
            self.assertEqual(window.yaml_filename_label.font().pixelSize(), window_font)
            self.assertEqual(dialog.ui_font_size(), 18)
            self.change_system_scheme(Qt.ColorScheme.Light)
            self.assertFalse(dialog._python_preamble_editor._dark_mode)
            return QDialog.DialogCode.Rejected

        with patch("makeproject.ui.window.TemplatePathsDialog.exec", new=cancel_after_live_preview):
            window._configure_template_locations()
        self.assertIsNone(window._settings_dialog)
        self.assertEqual(library.get_ui_font_size(), 12)
