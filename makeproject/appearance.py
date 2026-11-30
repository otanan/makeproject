"""Resolve the saved appearance policy without overriding the OS preference."""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication

from . import library


APPEARANCE_MODES = ("system", "light", "dark")


def load_appearance_mode() -> str:
    preferences = library.load_preferences()
    mode = preferences.get("appearance_mode")
    if mode in APPEARANCE_MODES:
        return mode
    # Retain the user's explicit choice when upgrading from the two-way toggle.
    legacy_dark_mode = preferences.get("dark_mode")
    if isinstance(legacy_dark_mode, bool):
        return "dark" if legacy_dark_mode else "light"
    return "system"


def system_color_scheme() -> Qt.ColorScheme:
    return QGuiApplication.styleHints().colorScheme()


def resolve_dark_mode(mode: str, system_scheme: Qt.ColorScheme | None = None) -> bool:
    if mode != "system":
        return mode == "dark"
    if system_scheme is None:
        system_scheme = system_color_scheme()
    # Unsupported platforms report Unknown; use the neutral light appearance.
    return system_scheme == Qt.ColorScheme.Dark


def save_appearance_mode(mode: str, dark_mode: bool):
    preferences = library.load_preferences()
    preferences["appearance_mode"] = mode
    # Keep the last chosen appearance readable by an older backed-up app.
    preferences["dark_mode"] = dark_mode
    library.save_preferences(preferences)
