"""Small, refreshable name catalog for editor suggestions.

Reading the catalog never reads file-template contents or evaluates Python.
The short cache avoids filesystem and YAML work on each completion keystroke;
in-app saves can invalidate it and explicit completion can force a refresh.
"""

import os
from pathlib import Path
from time import monotonic

from . import library


def _sorted_names(values):
    return tuple(sorted(
        {value for value in values if isinstance(value, str) and value},
        key=lambda value: (value.casefold(), value),
    ))


def _all_file_template_folders():
    """Include nested/empty folders without following directory symlinks."""
    root = library.get_file_templates_dir()
    folders = []
    for directory, children, _files in os.walk(root):
        directory = Path(directory)
        children[:] = [
            name for name in children
            if name not in library.IGNORED_TEMPLATE_DIRS
            and not (directory / name).is_symlink()
        ]
        folders.extend((directory / name).relative_to(root).as_posix() for name in children)
    return folders


class CompletionCatalog:
    """Cache suggestion names for one second, or until explicitly invalidated."""

    def __init__(self, ttl_seconds=1.0):
        self._ttl_seconds = max(0.0, float(ttl_seconds))
        self._expires_at = 0.0
        self._cached = None

    def invalidate(self):
        self._cached = None
        self._expires_at = 0.0

    def snapshot(self, force=False):
        now = monotonic()
        if not force and self._cached is not None and now < self._expires_at:
            return self._cached.copy()

        # A missing/unavailable library should not interrupt typing. Keep each
        # source independent so one inaccessible directory doesn't hide tokens.
        data = {}
        for key, reader in (
            ("file_templates", library.list_file_template_names),
            ("folders", _all_file_template_folders),
            ("project_templates", library.list_project_templates),
            ("tokens", library.load_custom_tokens),
        ):
            try:
                data[key] = _sorted_names(reader())
            except (OSError, ValueError, RuntimeError):
                data[key] = ()
        self._cached = data
        self._expires_at = monotonic() + self._ttl_seconds
        return data.copy()
