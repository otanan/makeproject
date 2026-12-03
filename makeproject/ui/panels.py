"""
Panels and controls used by the main MakeProject window.
"""

import sys
import subprocess
from html import escape
from pathlib import Path, PurePosixPath
from time import monotonic

from ..constants import Timing, Defaults, Dimensions

from PyQt6.QtCore import (
    Qt, QSize, QPoint, QRect, pyqtSignal, QTimer, QPropertyAnimation,
    QEasingCurve, QUrl, QThreadPool, QEvent
)
from PyQt6.QtGui import (
    QColor, QDesktopServices, QTextCursor, QPainter,
    QPainterPath, QPixmap
)
from PyQt6.QtWidgets import (
    QDialog, QFrame, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QListWidget, QListWidgetItem, QTextEdit, QTreeWidget,
    QTreeWidgetItem, QMessageBox, QMenu, QSplitter, QSizePolicy, QApplication, QStackedWidget
)

from ..styles import get_code_font, theme_colors
from ..diagnostics import SourceLocation
from .. import library
from ..highlighter import PythonHighlighter
from ..widgets import ToggleSwitch
from ..template_engine import parse_template_metadata
from .editors import CodeEditor
from .media_preview import MediaPreview
from .delete_confirmation_dialog import DeleteConfirmationDialog, DeleteFolderConfirmationDialog
from .name_conflict_dialog import NameConflictDialog
from .template_items import TemplateListItem, AddTemplateButton, FolderListItem
from .tree_rows import EmptyFolderRow, ElidedNameLabel, GuidedTreeRow, create_tree_drag_pixmap
from .preview_tree import GuidedPreviewTree, ROLE_FILE_COUNT


def _create_disclosure_icons():
    """Create and save disclosure triangle icons, returning file paths."""
    from tempfile import gettempdir

    icons_dir = Path(gettempdir()) / "makeproject_icons"
    icons_dir.mkdir(exist_ok=True)

    paths = {}

    for mode in ("dark", "light"):
        color = QColor("#6C7086") if mode == "dark" else QColor("#9CA3AF")

        closed_pixmap = QPixmap(12, 12)
        closed_pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(closed_pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        path = QPainterPath()
        path.moveTo(3, 1)
        path.lineTo(9, 6)
        path.lineTo(3, 11)
        path.closeSubpath()
        painter.drawPath(path)
        painter.end()

        closed_path = icons_dir / f"disclosure_closed_{mode}.png"
        closed_pixmap.save(str(closed_path))

        open_pixmap = QPixmap(12, 12)
        open_pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(open_pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        path = QPainterPath()
        path.moveTo(1, 3)
        path.lineTo(11, 3)
        path.lineTo(6, 9)
        path.closeSubpath()
        painter.drawPath(path)
        painter.end()

        open_path = icons_dir / f"disclosure_open_{mode}.png"
        open_pixmap.save(str(open_path))

        paths[mode] = (str(closed_path), str(open_path))

    return paths


_DISCLOSURE_ICON_PATHS = None


def _get_disclosure_icon_paths():
    """Get or create disclosure icon paths."""
    global _DISCLOSURE_ICON_PATHS
    if _DISCLOSURE_ICON_PATHS is None:
        _DISCLOSURE_ICON_PATHS = _create_disclosure_icons()
    return _DISCLOSURE_ICON_PATHS


def get_disclosure_stylesheet(dark_mode: bool = True) -> str:
    """Build a stylesheet string for tree disclosure icons."""
    paths = _get_disclosure_icon_paths()
    mode = "dark" if dark_mode else "light"
    closed_path, open_path = paths[mode]

    return f"""
        QTreeWidget::branch:has-children:!has-siblings:closed,
        QTreeWidget::branch:closed:has-children:has-siblings {{
            image: url({closed_path});
        }}
        QTreeWidget::branch:open:has-children:!has-siblings,
        QTreeWidget::branch:open:has-children:has-siblings {{
            image: url({open_path});
        }}
    """


# Data roles for template tree items
ROLE_ITEM_TYPE = Qt.ItemDataRole.UserRole  # "template", "folder", or "add_button"
ROLE_ITEM_PATH = Qt.ItemDataRole.UserRole + 1  # Full path (e.g., "folder/template")
ROLE_FOLDER_EXPANDED = Qt.ItemDataRole.UserRole + 2  # Folder expanded state
ROLE_TREE_DEPTH = Qt.ItemDataRole.UserRole + 3
ROLE_TREE_LAST_CHILD = Qt.ItemDataRole.UserRole + 4
ROLE_TREE_ANCESTOR_CONTINUATIONS = Qt.ItemDataRole.UserRole + 5
_INVALID_DROP_TARGET = object()


class _TemplateListMixin:
    """Shared filesystem drop semantics for both template lists."""

    def _on_tree_selection_changed(self, selected, deselected):
        # Only repaint affected rows, including selection changes during a
        # refresh and folder clicks that do not load a template into an editor.
        for index in (*selected.indexes(), *deselected.indexes()):
            item = self.template_list.itemFromIndex(index)
            widget = self.template_list.itemWidget(item)
            if isinstance(widget, GuidedTreeRow):
                widget.set_tree_selected(item.isSelected())

    def _folder_rename_hit(self, item, position):
        """Only the folder name/icon can begin rename; disclosure areas toggle."""
        if item is None or item.data(ROLE_ITEM_TYPE) != "folder":
            return False
        row = self.template_list.itemWidget(item)
        if not isinstance(row, FolderListItem) or row._editable:
            return False
        local = row.mapFrom(self.template_list.viewport(), position)
        return row.name_label.geometry().contains(local) or row.folder_icon.geometry().contains(local)

    def _remember_folder_press(self, event):
        self._folder_rename_press = None
        self._folder_double_click_release = False
        if event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position().toPoint()
        item = self.template_list.itemAt(position)
        if self._folder_rename_hit(item, position):
            self._folder_rename_press = (item.data(ROLE_ITEM_PATH), monotonic(), position)

    def _handle_folder_double_click(self, event):
        position = event.position().toPoint()
        item = self.template_list.itemAt(position)
        if (event.button() != Qt.MouseButton.LeftButton or item is None
                or item.data(ROLE_ITEM_TYPE) != "folder"):
            return False
        folder = item.data(ROLE_ITEM_PATH)
        previous = getattr(self, "_folder_rename_press", None)
        self._folder_rename_press = None
        self._folder_double_click_release = True
        self._drag_start_pos = None
        self._drag_source_name = None
        interval = min(Timing.FOLDER_RENAME_DOUBLE_CLICK_MS, QApplication.doubleClickInterval())
        deliberate = False
        if previous is not None and self._folder_rename_hit(item, position):
            path, pressed_at, pressed_position = previous
            elapsed_ms = (monotonic() - pressed_at) * 1000
            distance = (position - pressed_position).manhattanLength()
            deliberate = (
                path == folder
                and 0 <= elapsed_ms <= interval
                and distance <= QApplication.styleHints().mouseDoubleClickDistance()
            )
        if deliberate:
            self._click_timer.stop()
            self._pending_click_name = None
            self._start_rename_folder(folder)
        else:
            # Qt may classify two ordinary toggles as a double-click when the
            # system interval is longer. Treat its second press as a click,
            # then consume the release so the view cannot toggle it twice.
            self._finalize_pending_click()
            # A pending toggle can refresh the inventory and replace every row,
            # or hide this folder by collapsing its parent. Reacquire by path.
            item = self._tree_items.get(("folder", folder))
            if item is not None and not item.isHidden():
                self.template_list.setCurrentItem(item)
                self._on_item_clicked(item)
        return True

    def _capture_name_edit_state(self):
        """Retain active name edits through a structural library refresh."""
        states = {}
        for index in range(self.template_list.count()):
            item = self.template_list.item(index)
            widget = self.template_list.itemWidget(item)
            field = getattr(widget, "name_edit", None)
            if field is not None:
                key = (item.data(ROLE_ITEM_TYPE), item.data(ROLE_ITEM_PATH))
                states[key] = (
                    field.text(), field.cursorPosition(), field.selectionStart(),
                    len(field.selectedText().encode("utf-16-le")) // 2,
                    field.hasFocus() or field._initial_focus_pending,
                )
        self._name_edit_states = states

    def _focus_name_row(self, widget, kind, path):
        previous = getattr(self, "_name_edit_states", {}).get((kind, path))
        if previous is None:
            widget.focus_edit()
            return
        text, cursor, selection_start, selection_length, restore_focus = previous
        field = widget.name_edit
        field.setText(text)
        field.setCursorPosition(cursor)
        if selection_start >= 0:
            if cursor == selection_start:
                field.setSelection(selection_start + selection_length, -selection_length)
            else:
                field.setSelection(selection_start, selection_length)
        if restore_focus:
            field.request_initial_focus(select_all=False)

    def set_dark_mode(self, dark_mode: bool):
        self._list_dark_mode = dark_mode
        for index in range(self.template_list.count()):
            item = self.template_list.item(index)
            widget = self.template_list.itemWidget(item)
            if isinstance(widget, (TemplateListItem, FolderListItem, EmptyFolderRow, AddTemplateButton)):
                widget.set_dark_mode(dark_mode)
                item.setSizeHint(widget.sizeHint())
        if hasattr(self, "editor"):
            self.editor.set_dark_mode(dark_mode)
        if hasattr(self, "media_preview"):
            self.media_preview.set_dark_mode(dark_mode)

    @staticmethod
    def _parent_folders(path):
        parent = PurePosixPath(path).parent
        while parent != PurePosixPath("."):
            yield parent.as_posix()
            parent = parent.parent

    def _expand_folder_ancestors(self, folder):
        for path in (folder, *self._parent_folders(folder)):
            self._folder_expanded[path] = True

    def _remap_folder_states(self, old_name, new_name):
        for folder in list(self._folder_expanded):
            if folder == old_name or folder.startswith(old_name + "/"):
                value = self._folder_expanded.pop(folder)
                if new_name is not None:
                    self._folder_expanded[new_name + folder[len(old_name):]] = value

    def _capture_new_template_name(self):
        for index in range(self.template_list.count()):
            item = self.template_list.item(index)
            widget = self.template_list.itemWidget(item)
            if item.data(ROLE_ITEM_PATH) == "" and isinstance(widget, TemplateListItem) and widget.name_edit:
                self._draft_name_seed = widget.name_edit.text()
                return

    def _decorate_tree_row(self, item, depth, ancestor_continuations, last_child):
        item.setData(ROLE_TREE_DEPTH, depth)
        item.setData(ROLE_TREE_LAST_CHILD, last_child)
        item.setData(ROLE_TREE_ANCESTOR_CONTINUATIONS, ancestor_continuations)
        widget = self.template_list.itemWidget(item)
        widget.set_tree_position(depth, ancestor_continuations=ancestor_continuations, last_child=last_child)
        widget.set_dark_mode(self._list_dark_mode)
        widget.set_tree_selected(item.isSelected())
        item.setSizeHint(widget.sizeHint())
        path = item.data(ROLE_ITEM_PATH)
        if path:
            item.setToolTip(path)

    def _append_tree_item(self, item):
        """Append during a full refresh, or insert a newly revealed branch in place."""
        insertion = getattr(self, "_tree_insertion_row", None)
        if insertion is None:
            self.template_list.addItem(item)
        else:
            self.template_list.insertItem(insertion, item)
            self._tree_insertion_row += 1
        self._tree_items[(item.data(ROLE_ITEM_TYPE), item.data(ROLE_ITEM_PATH))] = item

    def _append_empty_folder_row(self, folder):
        item = QListWidgetItem()
        item.setData(ROLE_ITEM_TYPE, "empty")
        item.setData(ROLE_ITEM_PATH, folder)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsEnabled)
        self._append_tree_item(item)
        self.template_list.setItemWidget(item, EmptyFolderRow())
        return item

    def _append_folder_row(self, folder, expanded, file_count):
        editing = folder == self._renaming_folder
        widget = FolderListItem(folder, editable=editing, placeholder="Folder name...", expanded=expanded)
        display_name = self._get_folder_display_name(folder)
        if editing:
            widget.name_edit.setText(display_name)
            widget.name_edited.connect(self._on_folder_rename_confirmed)
            widget.name_canceled.connect(self._on_folder_rename_canceled)
            self._focus_name_row(widget, "folder", folder)
        else:
            widget.name_label.setText(display_name)
            widget.delete_clicked.connect(self._delete_folder)
            widget.toggled.connect(self._on_folder_toggled)
        widget.set_file_count(file_count)
        item = QListWidgetItem()
        item.setData(ROLE_ITEM_TYPE, "folder")
        item.setData(ROLE_ITEM_PATH, folder)
        item.setData(ROLE_FOLDER_EXPANDED, expanded)
        item.setSizeHint(widget.sizeHint())
        self._append_tree_item(item)
        self.template_list.setItemWidget(item, widget)
        return item

    def _append_new_template_row(self):
        is_project = isinstance(self, ProjectTemplatesPanel)
        widget = TemplateListItem(
            "", editable=True,
            placeholder="Template name..." if is_project else "filename.ext",
            auto_confirm_on_focus_out=not is_project,
        )
        widget.name_edited.connect(self._on_new_name_confirmed)
        widget.name_canceled.connect(self._on_new_name_canceled)
        widget.name_edit.setText(getattr(self, "_draft_name_seed", ""))
        item = QListWidgetItem()
        item.setData(ROLE_ITEM_TYPE, "template")
        item.setData(ROLE_ITEM_PATH, "")
        item.setSizeHint(widget.sizeHint())
        self._append_tree_item(item)
        self.template_list.setItemWidget(item, widget)
        self.template_list.setCurrentItem(item)
        self._focus_name_row(widget, "template", "")
        return item

    def _populate_template_tree(self, template_names, folders, unsaved_names):
        """Render a true hierarchy while retaining the list's editing/drop APIs."""
        self._tree_inventory = (list(template_names), list(folders))
        if not hasattr(self, "_list_dark_mode"):
            self._list_dark_mode = bool(library.get_preference("dark_mode", True))
        all_folders = set(folders)
        counts = {}
        for name in template_names:
            for folder in self._parent_folders(name):
                all_folders.add(folder)
                counts[folder] = counts.get(folder, 0) + 1
        for folder in tuple(all_folders):
            all_folders.update(self._parent_folders(folder))
        visible_names = [name for name in template_names if self._search_filter in name.lower()]
        if self._search_filter:
            visible_folders = {parent for name in visible_names for parent in self._parent_folders(name)}
        else:
            visible_folders = all_folders.copy()
        # An active name entry must remain visible while the list refreshes.
        for folder in (self._renaming_folder, self._new_template_folder if self._editing_new else None):
            if folder:
                visible_folders.add(folder)
                visible_folders.update(self._parent_folders(folder))
        if self._renaming_template and self._renaming_template in template_names:
            if self._renaming_template not in visible_names:
                visible_names.append(self._renaming_template)
            visible_folders.update(self._parent_folders(self._renaming_template))
        children = {}
        for folder in sorted(visible_folders, key=str.casefold):
            parent = PurePosixPath(folder).parent.as_posix()
            children.setdefault("" if parent == "." else parent, []).append(("folder", folder))
        for name in sorted(visible_names, key=str.casefold):
            parent = self._get_template_folder(name) or ""
            children.setdefault(parent, []).append(("template", name))
        if self._editing_new:
            children.setdefault(self._new_template_folder or "", []).append(("new", ""))
        elif isinstance(self, ProjectTemplatesPanel) and self._current_template is None and self._has_unsaved_changes:
            children.setdefault("", []).append(("draft", "untitled project"))

        self._tree_children = children
        self._tree_counts = counts
        self._tree_unsaved_names = unsaved_names
        self._tree_items = {}
        self._tree_populated_folders = set()
        self._tree_insertion_row = None
        self._append_tree_children("", 0, ())

    def _append_tree_children(self, parent, depth, continuations):
        self._tree_populated_folders.add(parent)
        entries = self._tree_children.get(parent, ())
        if not entries and parent:
            item = self._append_empty_folder_row(parent)
            self._decorate_tree_row(item, depth, continuations, True)
            return
        for index, (kind, path) in enumerate(entries):
            last_child = index == len(entries) - 1
            if kind == "folder":
                expanded = bool(self._search_filter) or self._folder_expanded.get(path, True)
                item = self._append_folder_row(path, expanded, self._tree_counts.get(path, 0))
            elif kind == "new":
                item = self._append_new_template_row()
            elif kind == "draft":
                widget = TemplateListItem("untitled project", auto_confirm_on_focus_out=False)
                widget.set_unsaved(True)
                widget.rename_requested.connect(self._start_draft_naming)
                item = QListWidgetItem()
                item.setData(ROLE_ITEM_TYPE, "template")
                item.setData(ROLE_ITEM_PATH, path)
                self._append_tree_item(item)
                self.template_list.setItemWidget(item, widget)
                self.template_list.setCurrentItem(item)
            else:
                self._add_template_item(path, self._tree_unsaved_names)
                item = self._tree_items[("template", path)]
            self._decorate_tree_row(item, depth, continuations, last_child)
            if kind == "folder" and expanded:
                child_continuations = continuations + (not last_child,) if depth else ()
                self._append_tree_children(path, depth + 1, child_continuations)

    def _toggle_tree_folder(self, folder, expanded):
        """Change just one branch without rebuilding rows, editors, or the inventory."""
        is_project = isinstance(self, ProjectTemplatesPanel)
        base = library.get_project_templates_dir() if is_project else library.get_file_templates_dir()
        # The library cache only stats directories when unchanged. A Finder edit
        # invalidates it and rebuilds the UI once, rather than on every toggle.
        if library._inventory(base, projects=is_project) != getattr(self, "_tree_inventory", None):
            self.refresh_list(immediate=True)
            self._select_item_by_path(folder)
            return
        item = getattr(self, "_tree_items", {}).get(("folder", folder))
        if item is None:
            self.refresh_list(immediate=True)
            self._select_item_by_path(folder)
            return
        # Search keeps every matching path visible, without changing saved state.
        shown_expanded = bool(self._search_filter) or expanded
        depth = item.data(ROLE_TREE_DEPTH)
        scroll_position = self.template_list.verticalScrollBar().value()
        refreshing = self._refreshing
        self._refreshing = True
        self.template_list.setUpdatesEnabled(False)
        try:
            item.setData(ROLE_FOLDER_EXPANDED, shown_expanded)
            self.template_list.itemWidget(item).set_expanded(shown_expanded)
            if shown_expanded and folder not in self._tree_populated_folders:
                continuations = tuple(item.data(ROLE_TREE_ANCESTOR_CONTINUATIONS))
                if depth:
                    continuations += (not item.data(ROLE_TREE_LAST_CHILD),)
                self._tree_insertion_row = self.template_list.row(item) + 1
                self._append_tree_children(folder, depth + 1, continuations)
            visible_at_depth = {depth: shown_expanded}
            for index in range(self.template_list.row(item) + 1, self.template_list.count()):
                child = self.template_list.item(index)
                child_depth = child.data(ROLE_TREE_DEPTH)
                if child_depth is None or child_depth <= depth:
                    break
                visible = visible_at_depth.get(child_depth - 1, False)
                child.setHidden(not visible)
                if child.data(ROLE_ITEM_TYPE) == "folder":
                    visible_at_depth[child_depth] = visible and bool(child.data(ROLE_FOLDER_EXPANDED))
            self.template_list.setCurrentItem(item)
            self.template_list.verticalScrollBar().setValue(scroll_position)
        finally:
            self._tree_insertion_row = None
            self._refreshing = refreshing
            self.template_list.setUpdatesEnabled(True)

    def _navigate_visible_row(self, direction):
        row = self.template_list.currentRow()
        index = row + direction if row >= 0 else (0 if direction > 0 else self.template_list.count() - 1)
        while 0 <= index < self.template_list.count():
            item = self.template_list.item(index)
            if not item.isHidden() and item.flags() & Qt.ItemFlag.ItemIsSelectable:
                self.template_list.setCurrentItem(item)
                return
            index += direction

    def _handle_tree_navigation(self, key):
        """Match tree-style Left/Right behavior without disturbing Up/Down."""
        item = self.template_list.currentItem()
        if item is None or key not in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            return False
        path = item.data(ROLE_ITEM_PATH)
        is_folder = item.data(ROLE_ITEM_TYPE) == "folder"
        expanded = bool(item.data(ROLE_FOLDER_EXPANDED))
        if key == Qt.Key.Key_Left:
            if is_folder and expanded and not self._search_filter:
                self._on_folder_toggled(path, False)
            elif path and "/" in path:
                self._select_item_by_path(self._get_template_folder(path))
            return True
        if is_folder:
            if not expanded:
                self._on_folder_toggled(path, True)
            else:
                child = self.template_list.item(self.template_list.row(item) + 1)
                if (child is not None and not child.isHidden()
                        and child.flags() & Qt.ItemFlag.ItemIsSelectable
                        and (child.data(ROLE_TREE_DEPTH) or 0) > (item.data(ROLE_TREE_DEPTH) or 0)):
                    self.template_list.setCurrentItem(child)
        return True

    def _drop_folder(self, item):
        """Resolve a container; action/editing rows are never drop destinations."""
        if item is None:
            return None
        kind = item.data(ROLE_ITEM_TYPE)
        if kind not in ("template", "folder", "empty"):
            return _INVALID_DROP_TARGET
        path = item.data(ROLE_ITEM_PATH)
        widget = self.template_list.itemWidget(item)
        if not path or getattr(widget, "_editable", False):
            return _INVALID_DROP_TARGET
        if kind in ("folder", "empty"):
            return path
        return self._get_template_folder(path)

    def _can_drop_in_folder(self, folder, source_name=None, source_kind=None):
        if folder is _INVALID_DROP_TARGET:
            return False
        if source_name and folder == self._get_template_folder(source_name):
            return False
        return not (source_kind == "folder" and source_name and folder
                    and (folder == source_name or folder.startswith(source_name + "/")))

    def _handle_drop(self, event):
        event.ignore()
        self._stop_drag_scroll()
        self._clear_drag_hover()
        try:
            source_name = bytes(event.mimeData().data(self._template_mime)).decode("utf-8")
        except UnicodeDecodeError:
            return
        if not source_name or event.source() not in (None, self.template_list):
            return
        target = self.template_list.itemAt(event.position().toPoint())
        folder = self._drop_folder(target)
        is_folder = bytes(event.mimeData().data(self._template_mime + "-kind")) == b"folder"
        if not self._can_drop_in_folder(folder, source_name, "folder" if is_folder else "template"):
            return
        move = self._move_folder if is_folder else self._move_template
        if move(source_name, folder):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()

    def _move_folder(self, source_name, folder):
        is_project = isinstance(self, ProjectTemplatesPanel)
        kind = "project_folder" if is_project else "folder"
        destination = f"{folder}/{PurePosixPath(source_name).name}" if folder else PurePosixPath(source_name).name
        if not self._prepare_reference_refactor(kind, source_name, destination):
            return False
        move = library.move_project_template_folder if is_project else library.move_file_template_folder
        list_names = library.get_project_templates_in_folder if is_project else library.get_file_templates_in_folder
        drafts = self._draft_store if is_project else self._drafts
        names = set(list_names(source_name))
        names.update(name for name in drafts if name.startswith(source_name + "/"))
        try:
            new_name = move(source_name, folder)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Unable to move folder", str(exc))
            return False
        if not new_name:
            QMessageBox.warning(self, "Unable to move folder", "That destination already contains this name or is inside the folder being moved.")
            return False
        if new_name == source_name:
            return False
        self._remap_folder_states(source_name, new_name)
        for name in sorted(names):
            self._remap_template_state(name, new_name + name[len(source_name):])
        self._notify_reference_refactor(kind, source_name, new_name)
        if folder:
            self._expand_folder_ancestors(folder)
        self._save_folder_states()
        self.refresh_list(immediate=True)
        self._select_item_by_path(new_name)
        if not is_project:
            self.templates_changed.emit()
        return True

    def _create_new_folder(self, parent=None):
        """Create a unique folder at the root or inside the context-menu folder."""
        is_project = isinstance(self, ProjectTemplatesPanel)
        base = library.get_project_templates_dir() if is_project else library.get_file_templates_dir()
        create = library.create_project_template_folder if is_project else library.create_file_template_folder
        folder_name = f"{parent}/New Folder" if parent else "New Folder"
        seed = folder_name
        index = 2
        while (base / folder_name).exists() or (base / folder_name).is_symlink():
            folder_name = f"{seed} ({index})"
            index += 1
        try:
            created = create(folder_name)
        except OSError as exc:
            QMessageBox.warning(self, "Unable to create folder", str(exc))
            return
        if not created:
            QMessageBox.warning(self, "Unable to create folder", "The destination is no longer available.")
            return
        self._expand_folder_ancestors(folder_name)
        self._save_folder_states()
        self._renaming_folder = folder_name
        self.refresh_list(immediate=True)
        self._select_item_by_path(folder_name)
        if not is_project:
            self.templates_changed.emit()

    def _show_root_context_menu(self, pos):
        menu = QMenu(self)
        new_template = menu.addAction("New Template")
        new_folder = menu.addAction("New Folder")
        action = menu.exec(self.template_list.viewport().mapToGlobal(pos))
        if action == new_template:
            self._create_new_template()
        elif action == new_folder:
            self._create_new_folder()

    def _move_template(self, source_name, folder):
        is_project = isinstance(self, ProjectTemplatesPanel)
        kind = "project" if is_project else "file"
        destination = f"{folder}/{PurePosixPath(source_name).name}" if folder else PurePosixPath(source_name).name
        if not self._prepare_reference_refactor(kind, source_name, destination):
            return False
        move_into = (library.move_project_template_to_folder if is_project
                     else library.move_file_template_to_folder)
        move_out = (library.move_project_template_out_of_folder if is_project
                    else library.move_file_template_out_of_folder)
        try:
            new_name = move_into(source_name, folder) if folder else move_out(source_name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Unable to move template", str(exc))
            return False
        if not new_name:
            QMessageBox.warning(
                self, "Unable to move template",
                "The destination already contains that name, or the source no longer exists.",
            )
            return False
        self._remap_template_state(source_name, new_name)
        self._notify_reference_refactor(kind, source_name, new_name)
        if folder:
            self._expand_folder_ancestors(folder)
        self.refresh_list(immediate=True)
        self._select_item_by_path(new_name)
        if not is_project:
            self.templates_changed.emit()
        return True

    def _prepare_reference_refactor(self, kind, old_name, new_name):
        """Check unsaved YAML before changing files, so drafts cannot lag behind."""
        from ..refactoring import rewrite_template_references
        try:
            validate = getattr(self.window(), "_validate_reference_refactor", None)
            if validate is not None:
                validate(kind, old_name, new_name)
            elif isinstance(self, ProjectTemplatesPanel):
                for text in self._draft_store.values():
                    rewrite_template_references(text, kind, old_name, new_name)
            return True
        except ValueError as exc:
            QMessageBox.warning(self, "Unable to update template references", str(exc))
            return False

    def _notify_reference_refactor(self, kind, old_name, new_name):
        if old_name == new_name:
            return
        if (isinstance(self, ProjectTemplatesPanel)
                and not hasattr(self.window(), "_validate_reference_refactor")):
            from ..refactoring import rewrite_template_references
            for name, text in list(self._draft_store.items()):
                self._draft_store[name] = rewrite_template_references(text, kind, old_name, new_name)
            self._original_content = rewrite_template_references(self._original_content, kind, old_name, new_name)
        self.references_changed.emit(kind, old_name, new_name)

    def _remap_template_state(self, old_name, new_name):
        is_project = isinstance(self, ProjectTemplatesPanel)
        drafts = self._draft_store if is_project else self._drafts
        if old_name in drafts:
            drafts[new_name] = drafts.pop(old_name)
        if self._current_template == old_name:
            self._current_template = new_name
            if not is_project:
                self._set_template_reference(new_name)
                self.editor.set_filename(new_name)
        if is_project:
            self.template_renamed.emit(old_name, new_name)

    def _setup_drag_feedback(self, layout):
        """Reserve a quiet footer so drag feedback never shifts the tree rows."""
        self._drag_feedback = QFrame()
        self._drag_feedback.setObjectName("templateDragFeedback")
        policy = self._drag_feedback.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        policy.setVerticalPolicy(QSizePolicy.Policy.Fixed)
        self._drag_feedback.setSizePolicy(policy)
        footer = QVBoxLayout(self._drag_feedback)
        footer.setContentsMargins(4, 5, 4, 4)
        footer.setSpacing(1)
        self._drag_status = ElidedNameLabel("Move to top level")
        self._drag_detail = ElidedNameLabel(" ")
        for label in (self._drag_status, self._drag_detail):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            footer.addWidget(label)
        font = self._drag_detail.font()
        font.setPointSizeF(max(9, font.pointSizeF() - 1))
        self._drag_detail.setFont(font)
        layout.addWidget(self._drag_feedback)
        self._drag_feedback.hide()

    def _clear_drag_target_rows(self):
        for widget in getattr(self, "_drag_hover_rows", ()):
            try:
                widget.set_tree_drop_target(False)
                widget.set_tree_drop_peer(False)
            except RuntimeError:
                pass  # A refresh may already have deleted this row.
        self._drag_hover_rows = []
        self._drag_hover_item = None

    def _update_drag_hover(self, target_item, *, copy=False):
        folder = self._drop_folder(target_item)
        source = None if copy else self._drag_source_name
        kind = None if copy else getattr(self, "_drag_source_kind", None)
        valid = self._can_drop_in_folder(folder, source, kind)
        key = (folder, source, kind, copy)
        if getattr(self, "_drag_hover_key", None) == key:
            return valid
        self._clear_drag_target_rows()
        self._drag_hover_key = key
        if not hasattr(self, "_drag_disabled_actions"):
            self._drag_disabled_actions = []
        for index in range(self.template_list.count()):
            item = self.template_list.item(index)
            widget = self.template_list.itemWidget(item)
            row_kind = item.data(ROLE_ITEM_TYPE)
            if row_kind == "add_button" and widget and widget.isEnabled():
                self._drag_disabled_actions.append(widget)
                widget.setEnabled(False)
            if not valid or item.isHidden() or not isinstance(widget, GuidedTreeRow):
                continue
            path = item.data(ROLE_ITEM_PATH)
            if row_kind == "folder" and path == folder:
                widget.set_tree_drop_target(True)
                self._drag_hover_item = item
                self._drag_hover_rows.append(widget)
            elif (row_kind == "template" and path and path != source
                  and not getattr(widget, "_editable", False)
                  and self._get_template_folder(path) == folder):
                widget.set_tree_drop_peer(True)
                self._drag_hover_rows.append(widget)
        colors = theme_colors(self._list_dark_mode)
        if valid:
            destination = folder.replace("/", " / ") if folder else "top level"
            headline = f"{'Copy' if copy else 'Move'} to {destination}"
            detail = self._get_template_display_name(source) if source else "Files from Finder"
        elif folder is _INVALID_DROP_TARGET:
            headline, detail = "Not a drop destination", "Choose a folder or the file list"
        elif source and folder == self._get_template_folder(source):
            headline = f"Already in {folder.replace('/', ' / ') if folder else 'top level'}"
            detail = "Releasing here leaves it in place"
        else:
            headline, detail = "Cannot move a folder into itself", "Choose another destination"
        self._drag_status.setText(headline)
        self._drag_status.setToolTip(headline)
        self._drag_detail.setText(detail)
        self._drag_detail.setToolTip(detail)
        self._drag_status.setStyleSheet(f"color: {colors['accent' if valid else 'muted']}; background: transparent;")
        self._drag_detail.setStyleSheet(f"color: {colors['muted']}; background: transparent;")
        self._drag_feedback.setStyleSheet(f"QFrame#templateDragFeedback {{ border: none; border-top: 1px solid {colors['border']}; background: transparent; }}")
        self._drag_feedback.show()
        return valid

    def _clear_drag_hover(self):
        self._drag_hover_key = None
        self._clear_drag_target_rows()
        for widget in getattr(self, "_drag_disabled_actions", ()):
            try:
                widget.setEnabled(True)
            except RuntimeError:
                pass
        self._drag_disabled_actions = []
        if hasattr(self, "_drag_feedback"):
            self._drag_feedback.hide()

    def _start_drag(self):
        """Use the same compact label and cleanup for both template libraries."""
        from PyQt6.QtCore import QMimeData
        from PyQt6.QtGui import QDrag

        if not self._drag_source_name:
            return
        source = self._drag_source_name
        kind = getattr(self, "_drag_source_kind", None) or "template"
        drag = QDrag(self.template_list)
        mime = QMimeData()
        mime.setData(self._template_mime, source.encode())
        mime.setData(self._template_mime + "-kind", kind.encode())
        drag.setMimeData(mime)
        drag.setPixmap(create_tree_drag_pixmap(
            self._get_template_display_name(source), "folder" if kind == "folder" else "file", self._list_dark_mode,
            self.template_list.font(), self.template_list.devicePixelRatioF(),
        ))
        # Put the small label below/right of the pointer, leaving the target clear.
        drag.setHotSpot(QPoint(-14, -16))
        item = getattr(self, "_tree_items", {}).get(("folder" if kind == "folder" else "template", source))
        row = self.template_list.itemWidget(item) if item is not None else None
        if isinstance(row, GuidedTreeRow):
            row.set_tree_drag_source(True)
        self._click_timer.stop()
        self._pending_click_name = None
        self._update_drag_hover(item)
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self._stop_drag_scroll()
            self._clear_drag_hover()
            if isinstance(row, GuidedTreeRow):
                try:
                    row.set_tree_drag_source(False)
                except RuntimeError:
                    pass
            self._drag_start_pos = None
            self._drag_source_name = None
            self._drag_source_kind = None
            self._mouse_click_in_progress = False
            drag.deleteLater()

    def _update_drag_autoscroll(self, position, *, copy=False):
        if not self.template_list.viewport().rect().contains(position):
            self._stop_drag_scroll()
            return
        self._drag_hover_position = QPoint(position)
        self._drag_hover_copy = copy
        if not hasattr(self, "_drag_scroll_timer"):
            self._drag_scroll_timer = QTimer(self)
            self._drag_scroll_timer.setInterval(50)
            self._drag_scroll_timer.timeout.connect(self._scroll_drag_view)
        height = self.template_list.viewport().height()
        self._drag_scroll_direction = -1 if position.y() < 24 else 1 if position.y() > height - 24 else 0
        if self._drag_scroll_direction:
            if not self._drag_scroll_timer.isActive():
                self._drag_scroll_timer.start()
        else:
            self._drag_scroll_timer.stop()

    def _scroll_drag_view(self):
        bar = self.template_list.verticalScrollBar()
        bar.setValue(bar.value() + self._drag_scroll_direction * bar.singleStep())
        position = getattr(self, "_drag_hover_position", None)
        if position is not None:
            self._update_drag_hover(self.template_list.itemAt(position), copy=self._drag_hover_copy)

    def _stop_drag_scroll(self):
        self._drag_hover_position = None
        if hasattr(self, "_drag_scroll_timer"):
            self._drag_scroll_timer.stop()

    def _update_unsaved_indicator(self):
        for index in range(self.template_list.count()):
            item = self.template_list.item(index)
            if item.data(ROLE_ITEM_PATH) == self._current_template:
                widget = self.template_list.itemWidget(item)
                if isinstance(widget, TemplateListItem):
                    widget.set_unsaved(self._has_unsaved_changes)
                    return
        if self._current_template is None and not self._editing_new:
            self.refresh_list()


class ProjectTemplatesPanel(_TemplateListMixin, QFrame):
    """Left panel: list of project templates with create/rename/delete and folder support."""

    _template_mime = "application/x-makeproject-template"

    template_selected = pyqtSignal(str)
    save_requested = pyqtSignal()
    new_template_requested = pyqtSignal()
    template_renamed = pyqtSignal(str, str)
    clear_requested = pyqtSignal()
    template_delete_requested = pyqtSignal(str)
    show_in_finder_requested = pyqtSignal(str)

    references_changed = pyqtSignal(str, str, str)

    def __init__(self, parent=None, draft_store=None):
        super().__init__(parent)
        self.setObjectName("projectTemplatesPanel")
        self.setProperty("class", "panel")

        self._current_template = None
        self._has_unsaved_changes = False
        self._original_content = ""
        self._draft_store = draft_store if draft_store is not None else {}
        self._editing_new = False
        self._new_template_folder = None  # Folder to create new template in
        self._renaming_template = None
        self._renaming_folder = None
        self._draft_name_seed = ""
        self._refreshing = False
        self._refresh_pending = False
        self._click_timer = QTimer()
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(Timing.CLICK_DEBOUNCE_MS)
        self._pending_click_name = None
        self._mouse_click_in_progress = False
        self._mouse_clear_timer = QTimer()
        self._mouse_clear_timer.setSingleShot(True)
        self._mouse_clear_timer.timeout.connect(self._clear_mouse_click_flag)

        # Debounce timer for refresh operations
        self._refresh_timer = QTimer()
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(Timing.REFRESH_DEBOUNCE_MS)
        self._refresh_timer.timeout.connect(self._execute_refresh)

        # Search filter state
        self._search_filter = ""  # Current search text
        self._search_timer = QTimer()
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)  # 150ms debounce for search
        self._search_timer.timeout.connect(self.refresh_list)

        # Folder expansion states
        self._folder_expanded = {}

        # Drag and drop state
        self._drag_start_pos = None
        self._drag_source_name = None
        self._drop_indicator_index = -1
        self._drop_target_folder = None
        self._drag_hover_item = None  # Currently highlighted drop target

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header = QLabel("Project templates")
        header.setProperty("class", "panelHeader")
        header.setToolTip("Saved project template configurations")
        layout.addWidget(header)

        # Search box for filtering templates
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search templates...")
        self.search_box.setProperty("class", "searchBox")
        self.search_box.textChanged.connect(self._on_search_text_changed)
        self.search_box.installEventFilter(self)
        layout.addWidget(self.search_box)

        self.template_list = QListWidget()
        self.template_list.selectionModel().selectionChanged.connect(self._on_tree_selection_changed)
        self.template_list.setSpacing(0)
        self.template_list.setViewportMargins(0, 0, 0, 0)
        self.template_list.itemClicked.connect(self._on_item_clicked)
        self.template_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.template_list.currentItemChanged.connect(self._on_current_item_changed)
        self.template_list.installEventFilter(self)
        self.template_list.viewport().installEventFilter(self)
        self.template_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.template_list.customContextMenuRequested.connect(self._show_context_menu)
        
        # Enable drag and drop (use DragDrop mode, not InternalMove, to prevent Qt's auto-reordering)
        self.template_list.setDragEnabled(True)
        self.template_list.setAcceptDrops(True)
        self.template_list.setDragDropMode(QListWidget.DragDropMode.DropOnly)
        self.template_list.setDropIndicatorShown(False)
        self.template_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.template_list.viewport().setAcceptDrops(True)
        
        layout.addWidget(self.template_list)
        self._setup_drag_feedback(layout)

        self.refresh_list()

    @staticmethod
    def _normalize_text(text: str) -> str:
        """Normalize line endings for stable comparisons."""
        return text.replace("\r\n", "\n").replace("\r", "\n")

    def _get_folder_display_name(self, folder: str) -> str:
        """Get display name for a folder (last component of path)."""
        return Path(folder).name

    def _get_template_display_name(self, name: str) -> str:
        """Get display name for a template (last component without folder)."""
        return Path(name).name

    def _get_template_folder(self, name: str) -> str | None:
        """Get the folder a template is in, or None if at root."""
        path = Path(name)
        if len(path.parts) > 1:
            return path.parent.as_posix()
        return None

    def refresh_list(self, immediate: bool = False):
        """Refresh the template list from disk with folder support (debounced).

        Args:
            immediate: If True, refresh immediately without debouncing.
        """
        if immediate:
            self._refresh_timer.stop()
            self._execute_refresh()
        else:
            # Cancel any pending refresh and schedule a new one
            if self._refresh_timer.isActive():
                self._refresh_timer.stop()
            self._refresh_timer.start()

    def _execute_refresh(self):
        """Execute the actual refresh logic (called after debounce)."""
        if self._refreshing:
            self._refresh_pending = True
            return
        self._refreshing = True
        self._clear_drag_hover()
        scroll_position = self.template_list.verticalScrollBar().value()
        selected = self.template_list.currentItem()
        selected_folder = selected.data(ROLE_ITEM_PATH) if selected and selected.data(ROLE_ITEM_TYPE) == "folder" else None
        self.template_list.setUpdatesEnabled(False)
        if self._editing_new:
            self._capture_new_template_name()
        self._capture_name_edit_state()
        self.template_list.clear()
        
        templates = library.list_project_templates()
        folders = library.list_project_template_folders()
        unsaved_names = set(self._draft_store.keys())
        if self._has_unsaved_changes and self._current_template:
            unsaved_names.add(self._current_template)
        self._populate_template_tree(templates, folders, unsaved_names)

        add_item = QListWidgetItem()
        add_widget = AddTemplateButton()
        add_widget.set_dark_mode(self._list_dark_mode)
        add_widget.clicked.connect(self._create_new_template)
        add_widget.folder_clicked.connect(self._create_new_folder)
        add_item.setData(ROLE_ITEM_TYPE, "add_button")
        add_item.setSizeHint(QSize(0, add_widget.sizeHint().height()))
        add_item.setFlags(
            add_item.flags()
            & ~Qt.ItemFlag.ItemIsSelectable
            & ~Qt.ItemFlag.ItemIsEnabled
        )
        self.template_list.addItem(add_item)
        self.template_list.setItemWidget(add_item, add_widget)

        if selected_folder and not (self._editing_new or self._renaming_folder or self._renaming_template):
            self._select_item_by_path(selected_folder)
        self.template_list.verticalScrollBar().setValue(scroll_position)
        self.template_list.setUpdatesEnabled(True)
        self._refreshing = False
        if self._refresh_pending:
            self._refresh_pending = False
            QTimer.singleShot(0, self._execute_refresh)

    def _add_template_item(self, name: str, unsaved_names: set, indent: bool = False):
        """Add a template item to the list."""
        display_name = self._get_template_display_name(name)
        
        if name == self._renaming_template:
            item = QListWidgetItem()
            widget = TemplateListItem(
                display_name,
                editable=True,
                placeholder="Template name...",
            )
            widget.name_edited.connect(
                lambda old, new, n=name: self._on_rename_confirmed(n, new)
            )
            widget.name_canceled.connect(lambda old: self._on_rename_canceled(name))
            widget.name_edit.setText(display_name)
            item.setData(ROLE_ITEM_TYPE, "template")
            item.setData(ROLE_ITEM_PATH, name)
            item.setSizeHint(widget.sizeHint())
            self._append_tree_item(item)
            self.template_list.setItemWidget(item, widget)
            self.template_list.setCurrentItem(item)
            self._focus_name_row(widget, "template", name)
        else:
            item = QListWidgetItem()
            widget = TemplateListItem(
                display_name,
            )
            # Tooltip will be loaded lazily on hover (see TemplateListItem.enterEvent)
            # Ignore emitted display name; use full path captured from the list item.
            widget.rename_requested.connect(lambda _unused=None, n=name: self._start_rename_template(n))
            widget.delete_clicked.connect(lambda n=name: self._delete_template(n))
            if name in unsaved_names:
                widget.set_unsaved(True)
            item.setData(ROLE_ITEM_TYPE, "template")
            item.setData(ROLE_ITEM_PATH, name)
            item.setSizeHint(widget.sizeHint())
            self._append_tree_item(item)
            self.template_list.setItemWidget(item, widget)

            if name == self._current_template:
                self.template_list.setCurrentItem(item)

    def _on_search_text_changed(self, text: str):
        """Handle search box text changes (debounced)."""
        self._search_filter = text.lower().strip()
        if self._search_timer.isActive():
            self._search_timer.stop()
        self._search_timer.start()

    def _on_folder_toggled(self, folder: str, expanded: bool):
        """Handle folder expand/collapse."""
        self._folder_expanded[folder] = expanded
        self._toggle_tree_folder(folder, expanded)
        self._save_folder_states()

    def _select_item_by_path(self, path: str):
        """Select an item in the list by its path."""
        for i in range(self.template_list.count()):
            item = self.template_list.item(i)
            if item and item.data(ROLE_ITEM_PATH) == path:
                self.template_list.setCurrentItem(item)
                return

    def _save_folder_states(self):
        """Save folder expanded states to preferences."""
        library.set_preference("project_template_folders_expanded", dict(self._folder_expanded))

    def _restore_folder_states(self):
        """Restore folder expanded states from preferences."""
        saved_states = library.get_preference("project_template_folders_expanded", {})
        if not isinstance(saved_states, dict):
            return
        # Only restore states for folders that currently exist
        folders = library.list_project_template_folders()
        for folder in folders:
            if folder in saved_states:
                self._folder_expanded[folder] = saved_states[folder]

    def _start_rename_folder(self, folder: str):
        """Start renaming a folder."""
        self._renaming_folder = folder
        self.refresh_list()

    def _on_folder_rename_confirmed(self, old_name: str, new_name: str):
        self._renaming_folder = None
        if new_name:
            new_name = (PurePosixPath(old_name).parent / new_name).as_posix()
        if old_name != new_name and new_name:
            if not self._prepare_reference_refactor("project_folder", old_name, new_name):
                self.refresh_list()
                return
            names = set(library.get_project_templates_in_folder(old_name))
            names.update(name for name in self._draft_store if name.startswith(f"{old_name}/"))
            try:
                renamed = library.rename_project_template_folder(old_name, new_name)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Unable to rename folder", str(exc))
                self.refresh_list()
                return
            if renamed:
                self._remap_folder_states(old_name, new_name)
                for name in names:
                    self._remap_template_state(name, new_name + name[len(old_name):])
                self._notify_reference_refactor("project_folder", old_name, new_name)
                self._save_folder_states()
            else:
                QMessageBox.warning(self, "Unable to rename folder", "That name already exists or is invalid.")
        self.refresh_list()

    def _on_folder_rename_canceled(self, old_name: str):
        """Handle folder rename cancellation."""
        self._renaming_folder = None
        self.refresh_list()

    def _delete_folder(self, folder: str):
        """Delete a folder and all its contents."""
        templates_in_folder = library.get_project_templates_in_folder(folder)
        dialog = DeleteFolderConfirmationDialog(
            folder, len(templates_in_folder), parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        
        if not library.delete_project_template_folder(folder):
            return
        for name in list(self._draft_store):
            if name.startswith(f"{folder}/"):
                self._draft_store.pop(name, None)
        self._remap_folder_states(folder, None)
        self._save_folder_states()

        # Clear current template if it was in the deleted folder
        if self._current_template and self._current_template.startswith(f"{folder}/"):
            self._current_template = None
            self._has_unsaved_changes = False
            self._original_content = ""
            self.clear_requested.emit()
        
        self.refresh_list()

    def _generate_unique_folder_name(self, base_name: str) -> str:
        """Generate a unique folder name."""
        existing = set(library.list_project_template_folders())
        if base_name not in existing:
            return base_name
        index = 1
        while True:
            candidate = f"{base_name} ({index})"
            if candidate not in existing:
                return candidate
            index += 1

    def eventFilter(self, obj, event):
        """Handle keyboard and drag-drop events for template list and search box."""
        from PyQt6.QtCore import QEvent, QMimeData
        from PyQt6.QtGui import QDrag

        # Handle keyboard events in search box
        if hasattr(self, 'search_box') and obj == self.search_box and event.type() == QEvent.Type.KeyPress:
            key = event.key()

            # Escape to clear search
            if key == Qt.Key.Key_Escape:
                self.search_box.clear()
                return True

            # Arrow keys to navigate template list
            elif key == Qt.Key.Key_Down:
                self._navigate_visible_row(1)
                return True

            elif key == Qt.Key.Key_Up:
                self._navigate_visible_row(-1)
                return True

            # Enter/Return to select template and load it
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                current = self.template_list.currentItem()
                if current:
                    item_type = current.data(ROLE_ITEM_TYPE)
                    if item_type == "template":
                        path = current.data(ROLE_ITEM_PATH)
                        if path:
                            if isinstance(self, ProjectTemplatesPanel):
                                self.template_selected.emit(path)
                            else:
                                self._load_template(path)
                return True

        if hasattr(self, 'template_list') and obj in (self.template_list, self.template_list.viewport()):
            if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
                if not event.mimeData().hasFormat(self._template_mime):
                    event.ignore()
                    return True
            if event.type() == QEvent.Type.MouseButtonPress:
                self._remember_folder_press(event)
                self._mouse_click_in_progress = True
                if event.button() == Qt.MouseButton.LeftButton:
                    self._drag_start_pos = event.position().toPoint()
                    item = self.template_list.itemAt(self._drag_start_pos)
                    if item:
                        item_type = item.data(ROLE_ITEM_TYPE)
                        if item_type in ("template", "folder"):
                            self._drag_source_kind = item_type
                            self._drag_source_name = item.data(ROLE_ITEM_PATH)
                        else:
                            self._drag_source_name = None
                    else:
                        self._drag_source_name = None
                        
            elif event.type() == QEvent.Type.MouseMove:
                if self._drag_start_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
                    # Inline add controls are not draggable.
                    if self._drag_source_name is None:
                        return True
                    # Start after the system drag threshold.
                    distance = (event.position().toPoint() - self._drag_start_pos).manhattanLength()
                    if distance >= QApplication.startDragDistance():
                        self._folder_rename_press = None
                        self._start_drag()
                        return True
                        
            elif event.type() == QEvent.Type.MouseButtonDblClick:
                if self._handle_folder_double_click(event):
                    return True

            elif event.type() == QEvent.Type.MouseButtonRelease:
                self._drag_start_pos = None
                self._drag_source_name = None
                self._mouse_clear_timer.start(0)
                if getattr(self, "_folder_double_click_release", False):
                    self._folder_double_click_release = False
                    return True
                
            elif event.type() == QEvent.Type.DragEnter:
                if event.mimeData().hasFormat("application/x-makeproject-template"):
                    event.acceptProposedAction()
                    return True
                    
            elif event.type() == QEvent.Type.DragMove:
                if event.mimeData().hasFormat("application/x-makeproject-template"):
                    drop_pos = event.position().toPoint()
                    target_item = self.template_list.itemAt(drop_pos)
                    valid = self._update_drag_hover(target_item)
                    self._update_drag_autoscroll(drop_pos)
                    if valid:
                        event.acceptProposedAction()
                    else:
                        event.ignore()
                    return True
                    
            elif event.type() == QEvent.Type.Drop:
                if event.mimeData().hasFormat("application/x-makeproject-template"):
                    self._clear_drag_hover()
                    self._handle_drop(event)
                    return True
                    
            elif event.type() == QEvent.Type.DragLeave:
                self._stop_drag_scroll()
                self._clear_drag_hover()
                
            elif event.type() == QEvent.Type.FocusOut:
                self._folder_rename_press = None
                self._finalize_pending_click()
                
            elif event.type() == QEvent.Type.KeyPress:
                if self._pending_click_name or self._click_timer.isActive():
                    self._finalize_pending_click()
                key = event.key()

                if key == Qt.Key.Key_Down:
                    current_row = self.template_list.currentRow()
                    if current_row >= self.template_list.count() - 2:
                        return True
                elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                    if self._handle_tree_navigation(key):
                        return True
                elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    current = self.template_list.currentItem()
                    if current:
                        item_type = current.data(ROLE_ITEM_TYPE)
                        widget = self.template_list.itemWidget(current)
                        if item_type == "template" and isinstance(widget, TemplateListItem) and not widget._editable:
                            path = current.data(ROLE_ITEM_PATH)
                            if path:
                                if path == "untitled project" and self._current_template is None and self._has_unsaved_changes:
                                    self._start_draft_naming(path)
                                else:
                                    self._renaming_template = path
                                    self.refresh_list()
                                return True
                        elif item_type == "folder" and isinstance(widget, FolderListItem) and not widget._editable:
                            folder = current.data(ROLE_ITEM_PATH)
                            if folder:
                                self._start_rename_folder(folder)
                                return True
        return super().eventFilter(obj, event)


    def _on_current_item_changed(self, current, previous):
        if self._refreshing or current is None:
            return
        if self._editing_new:
            return
        if self._mouse_click_in_progress or self._pending_click_name or self._click_timer.isActive():
            return
        
        item_type = current.data(ROLE_ITEM_TYPE)
        if item_type != "template":
            return
            
        path = current.data(ROLE_ITEM_PATH)
        widget = self.template_list.itemWidget(current)
        if isinstance(widget, TemplateListItem):
            if path and path != "untitled project" and not widget._editable and path != self._current_template:
                self.template_selected.emit(path)

    def _clear_mouse_click_flag(self):
        self._mouse_click_in_progress = False

    def _finalize_pending_click(self):
        self._click_timer.stop()
        if getattr(self, "_pending_click_type", None) == "folder":
            self._process_single_click_folder()
        else:
            self._process_single_click()
        self._mouse_click_in_progress = False

    def _show_context_menu(self, pos):
        item = self.template_list.itemAt(pos)
        if item is None or item.data(ROLE_ITEM_TYPE) == "add_button":
            self._show_root_context_menu(pos)
            return
        
        item_type = item.data(ROLE_ITEM_TYPE)
        item_path = item.data(ROLE_ITEM_PATH)
        widget = self.template_list.itemWidget(item)
        
        if item_type == "folder":
            if not isinstance(widget, FolderListItem) or widget._editable:
                return
            self.template_list.setCurrentItem(item)
            menu = QMenu(self)
            new_template_action = menu.addAction("New Template")
            new_folder_action = menu.addAction("New Folder")
            menu.addSeparator()
            rename_action = menu.addAction("Rename")
            show_action = menu.addAction("Show in Finder")
            menu.addSeparator()
            delete_action = menu.addAction("Delete")
            action = menu.exec(self.template_list.viewport().mapToGlobal(pos))
            if action == new_template_action:
                self._create_new_template(folder=item_path)
            elif action == new_folder_action:
                self._create_new_folder(parent=item_path)
            elif action == rename_action:
                self._start_rename_folder(item_path)
            elif action == show_action:
                folder_path = library.get_project_templates_dir() / item_path
                if folder_path.exists():
                    if sys.platform == "darwin":
                        subprocess.run(["open", "-R", str(folder_path)])
                    else:
                        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder_path)))
            elif action == delete_action:
                self._delete_folder(item_path)
            return
            
        if item_type != "template":
            return
        if not isinstance(widget, TemplateListItem) or widget._editable:
            return
        if not item_path:
            return
        content = library.load_project_template(item_path)
        if content is None:
            return
        self.template_list.setCurrentItem(item)
        menu = QMenu(self)
        rename_action = menu.addAction("Rename")
        duplicate_action = menu.addAction("Duplicate")
        
        # Add move options
        folder = self._get_template_folder(item_path)
        folders = library.list_project_template_folders()
        if folder or folders:
            move_menu = menu.addMenu("Move to")
            if folder:
                move_root_action = move_menu.addAction("Root")
            else:
                move_root_action = None
            for f in folders:
                if f != folder:
                    move_menu.addAction(f)
        else:
            move_menu = None
            move_root_action = None
        
        show_action = menu.addAction("Show in Finder")
        menu.addSeparator()
        delete_action = menu.addAction("Delete")
        action = menu.exec(self.template_list.viewport().mapToGlobal(pos))
        if action == rename_action:
            self._start_rename_template(item_path)
        elif action == duplicate_action:
            self._duplicate_template(item_path)
        elif action == show_action:
            self.show_in_finder_requested.emit(item_path)
        elif action == delete_action:
            self._delete_template(item_path)
        elif move_menu and action:
            if action == move_root_action:
                self._move_template(item_path, None)
            elif action.text() in folders:
                self._move_template(item_path, action.text())

    def _start_rename_template(self, name: str):
        self._click_timer.stop()
        self._pending_click_name = None
        self._renaming_template = name
        self.refresh_list()

    def _duplicate_template(self, name: str):
        content = library.load_project_template(name)
        if content is None:
            return
        new_name = self._next_available_template_name(name)
        try:
            library.save_project_template(new_name, content)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Unable to duplicate template", str(exc))
            return
        self.template_selected.emit(new_name)
        self._renaming_template = new_name
        self._pending_click_name = None
        self._click_timer.stop()
        parent = self._get_template_folder(new_name)
        if parent:
            self._expand_folder_ancestors(parent)
        self.refresh_list(immediate=True)

    def _on_item_clicked(self, item: QListWidgetItem):
        item_type = item.data(ROLE_ITEM_TYPE)
        item_path = item.data(ROLE_ITEM_PATH)
        widget = self.template_list.itemWidget(item)

        if item_type == "folder" and isinstance(widget, FolderListItem) and not widget._editable:
            if item_path:
                self._pending_click_type = "folder"
                self._pending_click_name = item_path
                self._pending_click_type = item_type
                if self._click_timer.receivers(self._click_timer.timeout) > 0:
                    self._click_timer.timeout.disconnect()
                self._click_timer.timeout.connect(self._process_single_click_folder)
                self._click_timer.setInterval(Timing.FOLDER_CLICK_DEBOUNCE_MS)
                self._click_timer.start()
        elif item_type == "template" and isinstance(widget, TemplateListItem):
            if item_path and item_path != "untitled project" and not widget._editable:
                if self._editing_new:
                    return
                if item_path == self._current_template:
                    return
                self._pending_click_name = item_path
                self._pending_click_type = item_type
                if self._click_timer.receivers(self._click_timer.timeout) > 0:
                    self._click_timer.timeout.disconnect()
                self._click_timer.timeout.connect(self._process_single_click)
                self._click_timer.setInterval(Timing.CLICK_DEBOUNCE_MS)
                self._click_timer.start()

    def _process_single_click(self):
        name = self._pending_click_name
        self._pending_click_name = None
        if name and not self._editing_new:
            self.template_selected.emit(name)

    def _process_single_click_folder(self):
        # Refreshing rows can deliver FocusOut synchronously on macOS. Consume
        # the pending click first so focus handling cannot toggle it again.
        folder = self._pending_click_name
        self._pending_click_name = None
        if folder:
            expanded = self._folder_expanded.get(folder, True)
            self._on_folder_toggled(folder, not expanded)

    def _on_item_double_clicked(self, item: QListWidgetItem):
        self._click_timer.stop()
        self._pending_click_name = None

        item_type = item.data(ROLE_ITEM_TYPE)
        item_path = item.data(ROLE_ITEM_PATH)
        widget = self.template_list.itemWidget(item)

        # Folder double-clicks are checked by the viewport timing handler.
        if item_type == "template" and isinstance(widget, TemplateListItem) and not widget._editable:
            if item_path:
                if item_path == "untitled project" and self._current_template is None and self._has_unsaved_changes:
                    self._start_draft_naming(item_path)
                else:
                    self._renaming_template = item_path
                    self.refresh_list()

    def _create_new_template(self, folder: str = None):
        """Start creating a new template with inline name editing."""
        self._current_template = None
        self._has_unsaved_changes = False
        self._original_content = ""
        self._editing_new = True
        self._new_template_folder = folder
        self._renaming_template = None
        self._draft_name_seed = ""
        # Reveal the entire parent path when creating inside nested folders.
        if folder:
            self._expand_folder_ancestors(folder)
        self.new_template_requested.emit()
        self.refresh_list()

    def _on_new_name_confirmed(self, old_name: str, new_name: str):
        if self._refreshing:
            return
        """Finalize a new template name entry."""
        self._draft_name_seed = ""
        name = new_name.strip()
        
        # Prepend folder path if creating in a folder
        if self._new_template_folder:
            name = f"{self._new_template_folder}/{name}"
        
        if library._project_template_path_from_name(name) is None:
            QMessageBox.warning(self, "Invalid template name", "Use a relative name without '..' or an absolute path.")
            self.refresh_list()
            return

        if name == "untitled project":
            name = self.get_unique_template_name(name)
        elif name in library.list_project_templates():
            decision = self._prompt_template_name_conflict(name)
            if decision == "cancel":
                self._editing_new = False
                self._new_template_folder = None
                self.refresh_list()
                return
            if decision == "keep":
                name = self._next_available_template_name(name)
        self._editing_new = False
        self._new_template_folder = None
        self._current_template = name
        self.save_requested.emit()

    def _on_new_name_canceled(self, old_name: str):
        if self._refreshing:
            return
        if self._editing_new and not self._draft_name_seed:
            pending_name = self.get_template_name().strip()
            if not pending_name:
                self._draft_name_seed = ""
                self._on_new_name_confirmed(old_name, "untitled project")
                return
        self._draft_name_seed = ""
        self._editing_new = False
        self._new_template_folder = None
        self.refresh_list()

    def _start_draft_naming(self, name: str):
        """Start naming an unsaved draft without clearing its content."""
        self._editing_new = True
        self._renaming_template = None
        self._draft_name_seed = name
        self.refresh_list()

    def _capture_new_template_name(self):
        name = ""
        for i in range(self.template_list.count()):
            widget = self.template_list.itemWidget(self.template_list.item(i))
            if isinstance(widget, TemplateListItem) and widget._editable:
                name = widget.get_name()
                break
        if name:
            self._draft_name_seed = name

    def _on_rename_confirmed(self, old_name: str, new_name: str):
        self._renaming_template = None
        new_basename = new_name.strip()
        if not new_basename:
            self.refresh_list()
            return
        
        # Preserve folder path when renaming
        old_folder = self._get_template_folder(old_name)
        if old_folder:
            full_new_name = f"{old_folder}/{new_basename}"
        else:
            full_new_name = new_basename
        
        normalized = library._sanitize_project_template_name(full_new_name)
        if normalized is None:
            QMessageBox.warning(self, "Unable to rename template", "That name is invalid.")
            self.refresh_list()
            return
        full_new_name = normalized.as_posix()
        if old_name == full_new_name:
            self.refresh_list()
            return

        old_path = library.get_project_template_path(old_name)
        if old_path.exists():
            if not self._prepare_reference_refactor("project", old_name, full_new_name):
                self.refresh_list()
                return
            try:
                renamed = library.rename_project_template(old_name, full_new_name)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Unable to rename template", str(exc))
                self.refresh_list()
                return
            if renamed:
                self._remap_template_state(old_name, full_new_name)
                self._notify_reference_refactor("project", old_name, full_new_name)
            else:
                QMessageBox.warning(self, "Unable to rename template", "That name already exists or is invalid.")
            self.refresh_list()
            return

        if old_name in self._draft_store:
            self._draft_store[full_new_name] = self._draft_store.pop(old_name)
        self._current_template = full_new_name
        self._has_unsaved_changes = True
        self.save_requested.emit()
        self.refresh_list()

    def _on_rename_canceled(self, old_name: str):
        self._renaming_template = None
        self.refresh_list()

    def _next_available_template_name(self, name: str) -> str:
        existing = set(library.list_project_templates())
        index = 1
        while True:
            candidate = f"{name} ({index})"
            if candidate not in existing:
                return candidate
            index += 1

    def get_unique_template_name(self, name: str) -> str:
        if not name:
            return name
        if name in library.list_project_templates():
            return self._next_available_template_name(name)
        return name

    def _prompt_template_name_conflict(self, name: str) -> str:
        dialog = NameConflictDialog(name, "Template", self)
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted:
            return dialog.choice
        return "cancel"

    def _delete_template(self, name: str):
        """Delete a template with confirmation dialog and slide animation."""
        # Show confirmation dialog
        display_name = self._get_template_display_name(name)
        dialog = DeleteConfirmationDialog(display_name, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        if dialog.choice != DeleteConfirmationDialog.Choice.DELETE:
            return

        prev_name = self.get_previous_template_name(name)
        for i in range(self.template_list.count()):
            item = self.template_list.item(i)
            item_path = item.data(ROLE_ITEM_PATH)
            widget = self.template_list.itemWidget(item)
            if isinstance(widget, TemplateListItem) and item_path == name:
                start_pos = widget.pos()
                end_pos = QPoint(-widget.width(), start_pos.y())

                animation = QPropertyAnimation(widget, b"pos")
                animation.setDuration(200)
                animation.setStartValue(start_pos)
                animation.setEndValue(end_pos)
                animation.setEasingCurve(QEasingCurve.Type.InQuad)

                def on_finished(template_name=name, prev=prev_name):
                    self.template_delete_requested.emit(template_name)
                    library.delete_project_template(template_name)
                    if template_name == self._current_template:
                        self._current_template = None
                        self._has_unsaved_changes = False
                        self._original_content = ""
                        if prev:
                            self.template_selected.emit(prev)
                        else:
                            self.clear_requested.emit()
                    self.refresh_list()

                animation.finished.connect(on_finished)
                animation.start()
                widget._delete_animation = animation
                return

        self.template_delete_requested.emit(name)
        library.delete_project_template(name)
        if name == self._current_template:
            self._current_template = None
            self._has_unsaved_changes = False
            self._original_content = ""
            if prev_name:
                self.template_selected.emit(prev_name)
            else:
                self.clear_requested.emit()
        self.refresh_list()

    def set_current_template(self, name: str, content: str = ""):
        self._current_template = name
        self._original_content = self._normalize_text(content)
        self._has_unsaved_changes = False
        self._editing_new = False
        self.refresh_list()

    def mark_unsaved_changes(self, current_content: str):
        """Update the unsaved indicator based on editor content."""
        has_changes = self._normalize_text(current_content) != self._original_content
        if has_changes != self._has_unsaved_changes:
            self._has_unsaved_changes = has_changes
            self._update_unsaved_indicator()

    def mark_saved(self, name: str, content: str):
        """Mark the current template as saved."""
        self._current_template = name
        self._original_content = self._normalize_text(content)
        self._has_unsaved_changes = False
        self._editing_new = False
        self.refresh_list()

    def clear_current_template(self):
        """Clear selection and reset edit state."""
        self._current_template = None
        self._original_content = ""
        self._has_unsaved_changes = False
        self._editing_new = False
        self._renaming_template = None
        self.refresh_list()

    def is_current_template(self, name: str) -> bool:
        return self._current_template == name

    def has_unsaved_changes(self) -> bool:
        return self._has_unsaved_changes

    def get_original_content(self) -> str:
        """Return the saved content used for dirty checks."""
        return self._original_content

    def get_current_template_name(self) -> str:
        return self._current_template or ""

    def is_editing_new(self) -> bool:
        return self._editing_new

    def get_previous_template_name(self, name: str) -> str:
        templates = library.list_project_templates()
        try:
            index = templates.index(name)
        except ValueError:
            return ""
        if index > 0:
            return templates[index - 1]
        return ""

    def finalize_new_template_name(self, default_name: str = "untitled project") -> str | None:
        """Finalize the inline new-template name, returning the resolved name."""
        if not self._editing_new:
            return self._current_template or ""

        name = ""
        for i in range(self.template_list.count()):
            widget = self.template_list.itemWidget(self.template_list.item(i))
            if isinstance(widget, TemplateListItem) and widget._editable:
                name = widget.get_name()
                break

        if not name:
            name = default_name

        if self._new_template_folder:
            name = f"{self._new_template_folder}/{name}"
        if library._project_template_path_from_name(name) is None:
            QMessageBox.warning(self, "Invalid template name", "Use a relative name without '..' or an absolute path.")
            return None

        if name == "untitled project":
            name = self.get_unique_template_name(name)
        elif name in library.list_project_templates():
            decision = self._prompt_template_name_conflict(name)
            if decision == "cancel":
                return None
            if decision == "keep":
                name = self._next_available_template_name(name)

        self._editing_new = False
        self._new_template_folder = None
        self._current_template = name
        return name

    def get_template_name(self) -> str:
        """Return the editable name when creating a new template."""
        if self._editing_new:
            for i in range(self.template_list.count()):
                widget = self.template_list.itemWidget(self.template_list.item(i))
                if isinstance(widget, TemplateListItem) and widget._editable:
                    return widget.get_name()
        return self._current_template or ""


class DetailsPanel(QFrame):
    """Right top panel: title and custom inputs."""

    values_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("detailsPanel")
        self.setProperty("class", "panel")
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )

        self._custom_fields = {}
        self._custom_field_specs = []
        self._field_animations = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        header = QLabel("Details")
        header.setProperty("class", "panelHeader")
        header.setToolTip("Project details for token substitution")
        layout.addWidget(header)

        title_row = QWidget()
        title_layout = QHBoxLayout(title_row)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(8)
        self.title_label = QLabel("Title")
        self.title_label.setProperty("class", "muted")
        self.title_label.setFixedWidth(72)
        title_layout.addWidget(self.title_label)
        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("My Project")
        self.title_input.setMinimumWidth(80)
        self.title_label.setBuddy(self.title_input)
        self.title_input.textChanged.connect(self.values_changed.emit)
        title_layout.addWidget(self.title_input, 1)
        layout.addWidget(title_row)

        self._custom_fields_container = QWidget()
        self._custom_fields_container.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Maximum,
        )
        self._custom_fields_layout = QVBoxLayout(self._custom_fields_container)
        self._custom_fields_layout.setSpacing(6)
        self._custom_fields_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._custom_fields_container)

    def get_title(self) -> str:
        return self.title_input.text()

    def _normalize_custom_field_specs(self, fields) -> list[tuple[str, str, str, str, str, str]]:
        specs = []
        seen = set()
        if not fields:
            return specs
        for field in fields:
            token = self._read_field_value(field, "token")
            if not token:
                continue
            token_key = token.lower()
            if token_key in seen:
                continue
            seen.add(token_key)
            label = self._read_field_value(field, "label") or token
            placeholder = self._read_field_value(field, "placeholder") or ""
            field_type = (
                self._read_field_value(field, "field_type")
                or self._read_field_value(field, "type")
                or "text"
            ).lower()
            default_value = self._read_field_value(field, "default")
            specs.append((token_key, token, label, placeholder, field_type, default_value))
        return specs

    def _read_field_value(self, field, key: str) -> str:
        if isinstance(field, dict):
            value = field.get(key)
        else:
            value = getattr(field, key, None)
        if value is None:
            return ""
        return str(value).strip()

    def _clear_custom_field_widgets(self):
        while self._custom_fields_layout.count():
            item = self._custom_fields_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

    def set_custom_fields(self, fields, *, animate: bool = True):
        specs = self._normalize_custom_field_specs(fields)
        if specs == self._custom_field_specs:
            return
        self._custom_field_specs = specs
        new_order = [spec[0] for spec in specs]
        for key in set(self._custom_fields) - set(new_order):
            field = self._custom_fields.pop(key)
            container = field["container"]
            self._custom_fields_layout.removeWidget(container)
            for animation in list(self._field_animations):
                if animation.targetObject() is container:
                    animation.stop()
                    self._field_animations.remove(animation)
            container.hide()
            container.deleteLater()
        for token_key, token, label, placeholder, field_type, default_value in specs:
            field = self._custom_fields.get(token_key)
            if field is None:
                container, label_widget, input_widget = self._create_field_widgets(label, placeholder)
                input_widget.textChanged.connect(self.values_changed.emit)
                field = {"label": label_widget, "widget": input_widget, "container": container}
                self._custom_fields[token_key] = field
                self._custom_fields_layout.addWidget(container)
                if animate:
                    self._animate_field_appearance(container)
                else:
                    container.show()
            field.update(token=token, default=default_value, field_type=field_type)
            field["label"].setText(label)
            field["widget"].setPlaceholderText(placeholder)
        self._rebuild_custom_fields_layout(new_order)
        self._align_field_labels()
        self._apply_tab_order()

    def get_custom_field_values(self, apply_defaults: bool = False) -> dict[str, str]:
        values = {}
        for field in self._custom_fields.values():
            if field.get("removing"):
                continue
            text = field["widget"].text()
            if apply_defaults and not text.strip() and field.get("default"):
                values[field["token"]] = field["default"]
            else:
                values[field["token"]] = text
        return values

    def set_custom_field_values(self, values: dict[str, str]):
        if not values:
            return
        normalized = {str(key).lower(): "" if value is None else str(value)
                      for key, value in values.items()}
        for key, field in self._custom_fields.items():
            if field.get("removing"):
                continue
            if key in normalized:
                field["widget"].setText(normalized[key])

    def clear_custom_field_values(self):
        for field in self._custom_fields.values():
            if field.get("removing"):
                continue
            field["widget"].clear()

    def _ordered_field_widgets(self):
        widgets = []
        for token_key, *_ in self._custom_field_specs:
            field = self._custom_fields.get(token_key)
            if not field or field.get("removing"):
                continue
            widgets.append(field["widget"])
        return widgets

    def _next_focus_outside_details(self):
        widget = self.title_input
        seen = set()
        while widget and widget not in seen:
            seen.add(widget)
            widget = widget.nextInFocusChain()
            if widget and not self.isAncestorOf(widget) and widget is not self:
                return widget
        return None

    def _apply_tab_order(self):
        widgets = [self.title_input] + self._ordered_field_widgets()
        if not widgets:
            return
        for first, second in zip(widgets, widgets[1:]):
            QWidget.setTabOrder(first, second)
        next_widget = self._next_focus_outside_details()
        if next_widget and widgets[-1] is not next_widget:
            QWidget.setTabOrder(widgets[-1], next_widget)

    def _create_field_widgets(self, label: str, placeholder: str):
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        label_widget = QLabel(label)
        label_widget.setProperty("class", "muted")
        label_widget.setWordWrap(True)
        input_widget = QLineEdit()
        input_widget.setMinimumWidth(80)
        input_widget.setPlaceholderText(placeholder)
        label_widget.setBuddy(input_widget)
        layout.addWidget(label_widget)
        layout.addWidget(input_widget, 1)
        container.setVisible(False)
        return container, label_widget, input_widget

    def _align_field_labels(self):
        labels = [self.title_label] + [field["label"] for field in self._custom_fields.values()]
        width = max(72, min(112, max(label.fontMetrics().horizontalAdvance(label.text()) for label in labels)))
        for label in labels:
            label.setFixedWidth(width)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, "title_label"):
            self._align_field_labels()

    def _rebuild_custom_fields_layout(self, order: list[str]):
        # Moving layout items does not reparent widgets or steal focus.
        for index, token_key in enumerate(order):
            container = self._custom_fields[token_key]["container"]
            current_index = self._custom_fields_layout.indexOf(container)
            if current_index != index:
                if current_index >= 0:
                    self._custom_fields_layout.takeAt(current_index)
                self._custom_fields_layout.insertWidget(index, container)

    def _animate_field_appearance(self, container: QWidget):
        container.setVisible(True)
        container.setMaximumHeight(16777215)
        container.adjustSize()
        target_height = container.sizeHint().height() or container.minimumSizeHint().height()
        if target_height <= 0:
            target_height = 48
        container.setMaximumHeight(0)
        animation = QPropertyAnimation(container, b"maximumHeight")
        animation.setDuration(180)
        animation.setStartValue(0)
        animation.setEndValue(target_height)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.finished.connect(lambda: container.setMaximumHeight(16777215))
        self._track_field_animation(animation)

    def _animate_field_removal(self, container: QWidget, token_key: str):
        container.setMaximumHeight(container.sizeHint().height())
        animation = QPropertyAnimation(container, b"maximumHeight")
        animation.setDuration(160)
        animation.setStartValue(container.maximumHeight())
        animation.setEndValue(0)
        animation.setEasingCurve(QEasingCurve.Type.InCubic)

        def cleanup():
            container.setVisible(False)
            container.setParent(None)
            container.deleteLater()
            self._custom_fields.pop(token_key, None)

        animation.finished.connect(cleanup)
        self._track_field_animation(animation)

    def _track_field_animation(self, animation: QPropertyAnimation):
        if not hasattr(self, "_field_animations"):
            self._field_animations = []
        self._field_animations.append(animation)

        def drop_animation():
            if animation in self._field_animations:
                self._field_animations.remove(animation)

        animation.finished.connect(drop_animation)
        animation.start()


class PreviewPanel(QFrame):
    """Right middle panel: file tree preview and content viewer."""

    generate_item_requested = pyqtSignal(str)  # Emits path of item to generate
    source_requested = pyqtSignal(object)  # Emits the diagnostic's SourceLocation.

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("previewPanel")
        self.setProperty("class", "panel")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header_layout = QHBoxLayout()

        self.header_label = QLabel("Generated files")
        self.header_label.setProperty("class", "panelHeader")
        self.header_label.setToolTip("Preview of the generated project structure")
        header_layout.addWidget(self.header_label)

        self.status_label = QLabel("")
        self.status_label.setProperty("class", "muted")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.status_label.setWordWrap(True)
        self.status_label.setOpenExternalLinks(False)
        self.status_label.linkActivated.connect(self._open_status_source)
        self._status_message = ""
        self._status_class = "muted"
        self._status_location = None
        header_layout.addWidget(self.status_label, 1)

        layout.addLayout(header_layout)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter = splitter

        self.tree = GuidedPreviewTree()
        self.tree.setMinimumHeight(90)
        self.tree.setHeaderHidden(True)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.currentItemChanged.connect(self._on_current_item_changed)
        self.tree.installEventFilter(self)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self._last_nav_direction = None

        self._dark_mode = True
        self._apply_disclosure_icons()

        splitter.addWidget(self.tree)

        self.content_view = CodeEditor(indent_size=4, placeholder="Empty file.")
        self.content_view.setReadOnly(True)
        self.content_view.setFont(get_code_font())
        self.content_view.setPlaceholderText("Empty file.")
        line_height = self.content_view.fontMetrics().height()
        self.content_view.setMinimumHeight((line_height * 3) + 16)
        self.binary_view = QTextEdit()
        self.binary_view.setReadOnly(True)
        self.media_preview = MediaPreview()
        self._content_stack = QStackedWidget()
        self._content_stack.addWidget(self.content_view)
        self._content_stack.addWidget(self.binary_view)
        self._content_stack.addWidget(self.media_preview)
        content_container = QWidget()
        content_layout = QVBoxLayout(content_container)
        content_layout.setContentsMargins(0, 6, 0, 0)
        content_layout.setSpacing(6)
        content_header = QHBoxLayout()
        self.content_name_label = QLabel("File preview")
        self.content_name_label.setObjectName("previewContentHeader")
        self.content_name_label.setProperty("class", "panelHeader")
        self.content_name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        content_header.addWidget(self.content_name_label, 1)
        content_kind = QLabel("Preview")
        content_kind.setProperty("class", "muted")
        content_header.addWidget(content_kind)
        content_layout.addLayout(content_header)
        content_layout.addWidget(self._content_stack, 1)
        splitter.addWidget(content_container)
        splitter.setCollapsible(0, False)
        splitter.setCollapsible(1, False)
        splitter.setSizes([260, 200])

        layout.addWidget(splitter, 1)

        self._file_contents = {}
        self._expansion_states = {}
        self._tree_structure_signature = None
        self._displayed_content = None
        self.status_label.installEventFilter(self)

    def set_project_name(self, name: str | None):
        self.header_label.setToolTip(f"Generated files for {name}" if name else "Preview of the generated project structure")

    def _set_status(self, message: str, status_class: str, location: SourceLocation | None = None):
        self._status_message = message
        self._status_class = status_class
        self._status_location = location if message and status_class in ("error", "warning") else None
        self._render_status()

    def _render_status(self):
        message = self._status_message
        location = self._status_location
        self.status_label.setProperty("class", self._status_class)
        self.status_label.style().polish(self.status_label)
        self.status_label.setAccessibleName(message)
        if location is None:
            self.status_label.setTextFormat(Qt.TextFormat.PlainText)
            self.status_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            self.status_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.status_label.setText(message)
            self.status_label.setToolTip("")
            self.status_label.setAccessibleDescription("")
            return

        name = location.name or "Project YAML"
        tooltip = f"Open {name} at line {location.line}"
        self.status_label.setToolTip(tooltip)
        self.status_label.setAccessibleDescription(tooltip)
        self.status_label.setTextFormat(Qt.TextFormat.RichText)
        self.status_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )
        self.status_label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # Retain the diagnostic wording, linking its source suffix when present.
        # The destination is held separately, never parsed from message text.
        suffixes = (
            f'(template "{location.name}", line {location.line})',
            f"(line {location.line})",
            f"line {location.line}",
        )
        linked = next((suffix for suffix in suffixes if message.endswith(suffix)), message)
        prefix = message[:-len(linked)] if linked else message
        colors = theme_colors(self._dark_mode)
        color = colors.get(self._status_class, colors["text"])
        self.status_label.setText(
            escape(prefix).replace("\n", "<br/>")
            + f'<a href="makeproject-source" style="color: {color}; text-decoration: underline;">'
            + escape(linked).replace("\n", "<br/>")
            + "</a>"
        )

    def _open_status_source(self, href: str):
        if href == "makeproject-source" and self._status_location is not None:
            self.source_requested.emit(self._status_location)

    def update_tree(
        self,
        root_node,
        status_message: str = None,
        status_kind: str = "error",
        status_location: SourceLocation | None = None,
    ):
        """Update the preview tree with file nodes."""
        if status_message and status_kind == "error":
            self._set_status(status_message, "error", status_location)
            return

        contents = {}
        folder_counts = {}

        def snapshot(node, parent_path=""):
            path = f"{parent_path}/{node.name}".lstrip("/")
            if not node.is_folder:
                contents[path] = node.content
            before = len(contents)
            children = tuple(snapshot(child, path) for child in node.children)
            if node.is_folder:
                folder_counts[path] = len(contents) - before
            return (node.name, node.is_folder, node.source_template, children)

        signature = tuple(snapshot(child) for child in root_node.children) if root_node else None
        if root_node and signature == self._tree_structure_signature:
            self._file_contents = contents
            count = len(contents)
            self._set_status(status_message or f"{count} file{'s' if count != 1 else ''}",
                             status_kind if status_message else "muted", status_location)
            self._update_content_for_item(self.tree.currentItem())
            return
        self._tree_structure_signature = signature

        if self.tree.topLevelItemCount():
            self._expansion_states = self._collect_expansion_states()

        selected_path = None
        current_item = self.tree.currentItem()
        if current_item:
            is_placeholder = current_item.data(0, Qt.ItemDataRole.UserRole + 2)
            if not is_placeholder:
                selected_path = current_item.data(0, Qt.ItemDataRole.UserRole)

        self.tree.blockSignals(True)
        self.tree.setUpdatesEnabled(False)
        self.tree.clearSelection()
        self.tree.setCurrentItem(None)

        if not root_node:
            if status_message:
                self._set_status(status_message, status_kind, status_location)
            else:
                self._set_status("No files", "muted")
            self.tree.clear()
            self._file_contents = {}
            self._clear_content_view()
            self.tree.setUpdatesEnabled(True)
            self.tree.blockSignals(False)
            return

        file_count = root_node.file_count()
        if status_message:
            self._set_status(status_message, status_kind, status_location)
        else:
            self._set_status(
                f"{file_count} file{'s' if file_count != 1 else ''}",
                "muted",
            )

        self.tree.clear()
        self._file_contents = {}
        expanded_paths = {
            path for path, expanded in self._expansion_states.items() if expanded
        }

        def add_node(parent_item, node, parent_path=""):
            item = QTreeWidgetItem([node.name])
            full_path = f"{parent_path}/{node.name}".lstrip("/")
            item.setData(0, Qt.ItemDataRole.UserRole, full_path)
            item.setData(0, Qt.ItemDataRole.UserRole + 1, node.is_folder)
            item.setToolTip(0, full_path)
            if node.is_folder:
                item.setData(0, ROLE_FILE_COUNT, folder_counts.get(full_path, 0))
            if node.source_template:
                item.setToolTip(0, f"{full_path}\nFrom project template: {node.source_template}")

            if parent_item:
                parent_item.addChild(item)
            else:
                self.tree.addTopLevelItem(item)

            if node.is_folder:
                for child in node.children:
                    add_node(item, child, full_path)
                if not node.children:
                    self._add_empty_folder_placeholder(item)
                if full_path in self._expansion_states:
                    item.setExpanded(self._expansion_states[full_path])
                else:
                    item.setExpanded(True)
            else:
                self._file_contents[full_path] = node.content

        for child in root_node.children:
            add_node(None, child)

        if selected_path and self._is_path_visible(selected_path, expanded_paths):
            item = self._find_item_by_path(selected_path)
            if item:
                self.tree.setCurrentItem(item)
                self._update_content_for_item(item)
            else:
                self._clear_content_view()
        else:
            self._clear_content_view()

        self.tree.setUpdatesEnabled(True)
        self.tree.blockSignals(False)

    def _collect_expansion_states(self):
        states = {}

        def walk(item):
            if item.data(0, Qt.ItemDataRole.UserRole + 1):
                path = item.data(0, Qt.ItemDataRole.UserRole)
                if path:
                    states[path] = item.isExpanded()
                for i in range(item.childCount()):
                    walk(item.child(i))

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))

        return states

    def _is_path_visible(self, path: str, expanded_paths: set) -> bool:
        if not path:
            return False
        parts = path.split("/")
        if len(parts) <= 1:
            return True
        current = ""
        for part in parts[:-1]:
            current = part if not current else f"{current}/{part}"
            if current not in expanded_paths:
                return False
        return True

    def _find_item_by_path(self, path: str):
        def search(item):
            if item.data(0, Qt.ItemDataRole.UserRole) == path:
                return item
            for i in range(item.childCount()):
                result = search(item.child(i))
                if result:
                    return result
            return None

        for i in range(self.tree.topLevelItemCount()):
            result = search(self.tree.topLevelItem(i))
            if result:
                return result
        return None

    def _add_empty_folder_placeholder(self, parent_item):
        placeholder = QTreeWidgetItem(["Empty folder"])
        placeholder.setData(0, Qt.ItemDataRole.UserRole, None)
        placeholder.setData(0, Qt.ItemDataRole.UserRole + 1, False)
        placeholder.setData(0, Qt.ItemDataRole.UserRole + 2, True)
        font = placeholder.font(0)
        font.setItalic(True)
        placeholder.setFont(0, font)
        placeholder.setForeground(0, QColor(128, 128, 128))
        placeholder.setFlags(placeholder.flags() & ~Qt.ItemFlag.ItemIsSelectable & ~Qt.ItemFlag.ItemIsEnabled)
        parent_item.addChild(placeholder)

    def eventFilter(self, obj, event):
        """Activate diagnostic links and skip Empty folder placeholders."""
        from PyQt6.QtCore import QEvent
        if obj == self.status_label and event.type() == QEvent.Type.KeyPress:
            modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            if (self._status_location is not None and not modifiers
                    and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)):
                self._open_status_source("makeproject-source")
                return True
        if obj == self.tree and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            current = self.tree.currentItem()

            if current and key == Qt.Key.Key_Down:
                is_folder = current.data(0, Qt.ItemDataRole.UserRole + 1)
                if is_folder and current.isExpanded() and current.childCount() > 0:
                    first_child = current.child(0)
                    if first_child and first_child.data(0, Qt.ItemDataRole.UserRole + 2):
                        next_item = self._get_next_item_after(current)
                        if next_item:
                            self.tree.setCurrentItem(next_item)
                            self._update_content_for_item(next_item)
                            return True

            elif current and key == Qt.Key.Key_Up:
                prev_item = self._get_previous_visible_item(current)
                if prev_item and prev_item.data(0, Qt.ItemDataRole.UserRole + 2):
                    parent = prev_item.parent()
                    if parent:
                        self.tree.setCurrentItem(parent)
                        self._update_content_for_item(parent)
                        return True

            elif current and key == Qt.Key.Key_Left:
                # Collapse folder when pressing left arrow
                is_folder = current.data(0, Qt.ItemDataRole.UserRole + 1)
                if is_folder and current.isExpanded():
                    current.setExpanded(False)
                    return True

            elif current and key == Qt.Key.Key_Right:
                # Expand folder when pressing right arrow
                is_folder = current.data(0, Qt.ItemDataRole.UserRole + 1)
                if is_folder and not current.isExpanded():
                    current.setExpanded(True)
                    return True

        return super().eventFilter(obj, event)

    def _get_previous_visible_item(self, item):
        return self.tree.itemAbove(item)

    def _clear_content_view(self):
        self._displayed_content = None
        self.content_name_label.setText("File preview")
        self.content_name_label.setToolTip("")
        self.media_preview.clear()
        self._content_stack.setCurrentWidget(self.content_view)
        self.content_view.clear()
        self.content_view.setPlaceholderText("Select a file to preview its contents.")

    def _update_content_for_item(self, item):
        if item is None:
            return
        if item.data(0, Qt.ItemDataRole.UserRole + 1):
            self._clear_content_view()
            return
        path = item.data(0, Qt.ItemDataRole.UserRole)
        self.content_name_label.setText(Path(path).name if path else "File preview")
        self.content_name_label.setToolTip(path or "")
        content = self._file_contents.get(path, "")
        state = (path, content)
        if self._displayed_content == state:
            return
        same_path = self._displayed_content is not None and self._displayed_content[0] == path
        self._displayed_content = state
        if self.media_preview.supports_file(path or ""):
            self._content_stack.setCurrentWidget(self.media_preview)
            self.media_preview.set_content(path, content)
            return
        self.media_preview.clear()
        if isinstance(content, bytes):
            self._content_stack.setCurrentWidget(self.binary_view)
            self.binary_view.clear()
            filename = Path(path).name
            size_kb = len(content) / 1024
            size = (f"{len(content)} bytes" if size_kb < 1 else
                    f"{size_kb:.1f} KB" if size_kb < 1024 else f"{size_kb / 1024:.1f} MB")
            self.binary_view.setPlaceholderText(f"{filename}\n{size}\n\nBinary file; open in an external viewer.")
            return
        self._content_stack.setCurrentWidget(self.content_view)
        vertical = self.content_view.verticalScrollBar().value() if same_path else 0
        horizontal = self.content_view.horizontalScrollBar().value() if same_path else 0
        self.content_view.set_filename(path or "")
        self.content_view.setPlainText(content)
        self.content_view.setPlaceholderText("Empty file.")
        self.content_view.verticalScrollBar().setValue(vertical)
        self.content_view.horizontalScrollBar().setValue(horizontal)

    def _show_context_menu(self, pos):
        """Show context menu for tree items."""
        item = self.tree.itemAt(pos)
        if item is None:
            return

        is_placeholder = item.data(0, Qt.ItemDataRole.UserRole + 2)
        if is_placeholder:
            return

        path = item.data(0, Qt.ItemDataRole.UserRole)
        is_folder = item.data(0, Qt.ItemDataRole.UserRole + 1)

        menu = QMenu(self)

        if is_folder:
            generate_action = menu.addAction("Generate this folder")
        else:
            generate_action = menu.addAction("Generate this file")

        action = menu.exec(self.tree.viewport().mapToGlobal(pos))

        if action == generate_action:
            self.generate_item_requested.emit(path)

    def _on_item_clicked(self, item: QTreeWidgetItem):
        if item is None:
            return
        is_placeholder = item.data(0, Qt.ItemDataRole.UserRole + 2)
        if is_placeholder:
            return
        self._update_content_for_item(item)

    def _on_current_item_changed(self, current: QTreeWidgetItem, previous: QTreeWidgetItem):
        if current is None:
            return
        is_placeholder = current.data(0, Qt.ItemDataRole.UserRole + 2)
        if is_placeholder:
            parent = current.parent()
            if parent:
                self.tree.setCurrentItem(parent)
            return
        self._update_content_for_item(current)

    def _get_next_item_after(self, item):
        parent = item.parent()
        if parent:
            index = parent.indexOfChild(item)
            for i in range(index + 1, parent.childCount()):
                sibling = parent.child(i)
                if not sibling.data(0, Qt.ItemDataRole.UserRole + 2):
                    return sibling
            return self._get_next_item_after(parent)
        else:
            index = self.tree.indexOfTopLevelItem(item)
            if index + 1 < self.tree.topLevelItemCount():
                return self.tree.topLevelItem(index + 1)
        return None

    def _apply_disclosure_icons(self):
        self.tree.set_dark_mode(self._dark_mode)

    def set_dark_mode(self, dark_mode: bool):
        self._dark_mode = dark_mode
        self.content_view.set_dark_mode(dark_mode)
        self.media_preview.set_dark_mode(dark_mode)
        self._render_status()
        self._apply_disclosure_icons()
        self.tree.update()


class FileTemplatesPanel(_TemplateListMixin, QFrame):
    """Bottom center panel: file templates list and editor with folder support."""

    _template_mime = "application/x-makeproject-filetemplate"

    insert_reference = pyqtSignal(str)
    template_delete_requested = pyqtSignal(str)
    templates_changed = pyqtSignal()
    generate_file_requested = pyqtSignal(str, object)  # Emits (template_name, content)

    references_changed = pyqtSignal(str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("fileTemplatesPanel")
        self.setProperty("class", "panel")
        self.setAcceptDrops(True)

        self._current_template = None
        self._has_unsaved_changes = False
        self._original_content = ""
        self._drafts = {}
        self._editing_new = False
        self._new_template_folder = None  # Folder to create new template in
        self._renaming_template = None
        self._renaming_folder = None
        self._refreshing = False
        self._refresh_pending = False
        self._click_timer = QTimer()
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(Timing.CLICK_DEBOUNCE_MS)
        self._pending_click_name = None
        self._mouse_click_in_progress = False
        self._mouse_clear_timer = QTimer()
        self._mouse_clear_timer.setSingleShot(True)
        self._mouse_clear_timer.timeout.connect(self._clear_mouse_click_flag)

        # Debounce timer for refresh operations
        self._refresh_timer = QTimer()
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(Timing.REFRESH_DEBOUNCE_MS)
        self._refresh_timer.timeout.connect(self._execute_refresh)

        # Search filter state
        self._search_filter = ""  # Current search text
        self._search_timer = QTimer()
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)  # 150ms debounce for search
        self._search_timer.timeout.connect(self.refresh_list)

        # Folder expansion states
        self._folder_expanded = {}

        # Drag and drop state
        self._drag_start_pos = None
        self._drag_source_name = None
        self._drag_hover_item = None  # Currently highlighted drop target
        self._import_job = None

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(8, 4, 12, 8)
        main_layout.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter = splitter
        splitter.setChildrenCollapsible(False)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(8)

        # Search box for filtering templates
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search templates...")
        self.search_box.setProperty("class", "searchBox")
        self.search_box.textChanged.connect(self._on_search_text_changed)
        self.search_box.installEventFilter(self)
        left_layout.addWidget(self.search_box)

        self.template_list = QListWidget()
        self.template_list.selectionModel().selectionChanged.connect(self._on_tree_selection_changed)
        self.template_list.setMinimumWidth(140)
        self.template_list.setSpacing(0)
        self.template_list.setViewportMargins(0, 0, 0, 0)
        self.template_list.itemClicked.connect(self._on_item_clicked)
        self.template_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.template_list.currentItemChanged.connect(self._on_current_item_changed)
        self.template_list.installEventFilter(self)
        self.template_list.viewport().installEventFilter(self)
        self.template_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.template_list.customContextMenuRequested.connect(self._show_context_menu)
        
        # Enable drag and drop (use DragDrop mode, not InternalMove, to prevent Qt's auto-reordering)
        self.template_list.setDragEnabled(True)
        self.template_list.setAcceptDrops(True)
        self.template_list.setDragDropMode(QListWidget.DragDropMode.DropOnly)
        self.template_list.setDropIndicatorShown(False)
        self.template_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.template_list.viewport().setAcceptDrops(True)
        
        left_layout.addWidget(self.template_list, 1)
        self._setup_drag_feedback(left_layout)

        self.import_status = QLabel()
        self.import_status.setProperty("class", "muted")
        self.import_status.setWordWrap(True)
        self.import_status.hide()
        left_layout.addWidget(self.import_status)

        splitter.addWidget(left_widget)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        self.editor_header = QLabel("File template")
        self.editor_header.setObjectName("fileTemplateHeader")
        self.editor_header.setProperty("class", "panelHeader")
        self.editor_header.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        right_layout.addWidget(self.editor_header)
        self.editor = CodeEditor(
            indent_size=4,
            placeholder="Template content\nSupports {mp:Token} syntax...",
        )
        self.editor.textChanged.connect(self._track_unsaved_changes)
        self.editor.installEventFilter(self)
        self.editor.viewport().installEventFilter(self)
        self.media_preview = MediaPreview()
        self._editor_stack = QStackedWidget()
        self._editor_stack.setMinimumWidth(160)
        self._editor_stack.addWidget(self.editor)
        self._editor_stack.addWidget(self.media_preview)
        right_layout.addWidget(self._editor_stack, 1)

        ref_layout = QHBoxLayout()
        self.reference_label = QLabel("Reference: template: <name>")
        self.reference_label.setProperty("class", "reference")
        self.reference_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        ref_layout.addWidget(self.reference_label)

        ref_layout.addStretch()

        self.insert_btn = QPushButton("Insert file template")
        self.insert_btn.clicked.connect(self._insert_reference)
        ref_layout.addWidget(self.insert_btn)

        right_layout.addLayout(ref_layout)
        splitter.addWidget(right_widget)

        splitter.setSizes([180, 400])

        main_layout.addWidget(splitter, 1)

        self.refresh_list()

    def _set_template_reference(self, name=None):
        self.reference_label.setText(f"Reference: template: {name}" if name else "Reference: template: <name>")
        self.reference_label.setToolTip(self.reference_label.text())
        self.editor_header.setText(Path(name).name if name else "File template")
        self.editor_header.setToolTip(name or "Reusable file content template")

    def _show_text_editor(self):
        self.media_preview.clear()
        self._editor_stack.setCurrentWidget(self.editor)
        self.editor.setReadOnly(False)
        self.editor.set_filename("")
        self.editor.setPlaceholderText("Template content\nSupports {mp:Token} syntax...")

    def _accepts_drop(self, mime):
        return self._import_job is None and (
            mime.hasFormat(self._template_mime)
            or (mime.hasUrls() and any(url.isLocalFile() for url in mime.urls()))
        )

    def _handle_drop(self, event):
        if event.mimeData().hasFormat(self._template_mime):
            super()._handle_drop(event)
        else:
            self._import_dropped_urls(event, event.position().toPoint())

    def _import_dropped_urls(self, event, position):
        event.ignore()
        self._stop_drag_scroll()
        self._clear_drag_hover()
        if not self._accepts_drop(event.mimeData()):
            return
        sources = list(dict.fromkeys(Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()))
        if not sources:
            return
        target = self.template_list.itemAt(position)
        folder = self._drop_folder(target)
        if not self._can_drop_in_folder(folder):
            return
        from .import_jobs import FileImportJob
        self._import_job = FileImportJob(sources, folder)
        self._import_job.signals.finished.connect(self._finish_import)
        self.import_status.setText(f"Importing {len(sources)} item{'s' if len(sources) != 1 else ''}…")
        self.import_status.show()
        self.template_list.setEnabled(False)
        self.search_box.setEnabled(False)
        QThreadPool.globalInstance().start(self._import_job)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def _finish_import(self, imported, errors):
        self._import_job = None
        self.template_list.setEnabled(True)
        self.search_box.setEnabled(True)
        self.import_status.hide()
        if imported:
            self.search_box.clear()
            self._search_filter = ""
            for name in imported:
                parent = self._get_template_folder(name)
                if parent:
                    self._expand_folder_ancestors(parent)
            self._save_folder_states()
            self.refresh_list(immediate=True)
            unnamed_draft = self._current_template is None and bool(self.editor.toPlainText())
            if not self._editing_new and not unnamed_draft:
                self._select_item_by_path(imported[-1])
            self.templates_changed.emit()
        if errors:
            QMessageBox.warning(self, "Some items could not be imported", "\n\n".join(errors))

    def dragEnterEvent(self, event):
        if self._accepts_drop(event.mimeData()) and event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._accepts_drop(event.mimeData()) and event.mimeData().hasUrls():
            position = self.template_list.viewport().mapFrom(self, event.position().toPoint())
            self._update_drag_autoscroll(position, copy=True)
            if self._update_drag_hover(self.template_list.itemAt(position), copy=True):
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
            else:
                event.ignore()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._clear_drag_hover()
        event.accept()

    def dropEvent(self, event):
        position = self.template_list.viewport().mapFrom(self, event.position().toPoint())
        self._import_dropped_urls(event, position)

    def _reset_editor_scroll(self):
        self.editor.horizontalScrollBar().setValue(0)
        self.editor.verticalScrollBar().setValue(0)

    def _get_folder_display_name(self, folder: str) -> str:
        """Get display name for a folder (last component of path)."""
        return Path(folder).name

    def _get_template_display_name(self, name: str) -> str:
        """Get display name for a template (last component without folder)."""
        return Path(name).name

    def _get_template_folder(self, name: str) -> str | None:
        """Get the folder a template is in, or None if at root."""
        path = Path(name)
        if len(path.parts) > 1:
            return path.parent.as_posix()
        return None

    def refresh_list(self, immediate: bool = False):
        """Refresh the template list from disk with folder support (debounced).

        Args:
            immediate: If True, refresh immediately without debouncing.
        """
        if immediate:
            self._refresh_timer.stop()
            self._execute_refresh()
        else:
            # Cancel any pending refresh and schedule a new one
            if self._refresh_timer.isActive():
                self._refresh_timer.stop()
            self._refresh_timer.start()

    def _execute_refresh(self):
        """Execute the actual refresh logic (called after debounce)."""
        if self._refreshing:
            self._refresh_pending = True
            return
        self._refreshing = True
        self._clear_drag_hover()
        scroll_position = self.template_list.verticalScrollBar().value()
        selected = self.template_list.currentItem()
        selected_folder = selected.data(ROLE_ITEM_PATH) if selected and selected.data(ROLE_ITEM_TYPE) == "folder" else None
        self.template_list.setUpdatesEnabled(False)
        if self._editing_new:
            self._capture_new_template_name()
        self._capture_name_edit_state()
        self.template_list.clear()

        template_names = library.list_file_template_names()
        folders = library.list_file_template_folders()
        unsaved_names = set(self._drafts.keys())
        if self._has_unsaved_changes and self._current_template:
            unsaved_names.add(self._current_template)
        self._populate_template_tree(template_names, folders, unsaved_names)

        add_item = QListWidgetItem()
        add_widget = AddTemplateButton()
        add_widget.set_dark_mode(self._list_dark_mode)
        add_widget.clicked.connect(self._create_new_template)
        add_widget.folder_clicked.connect(self._create_new_folder)
        add_item.setData(ROLE_ITEM_TYPE, "add_button")
        add_item.setSizeHint(QSize(0, add_widget.sizeHint().height()))
        add_item.setFlags(
            add_item.flags()
            & ~Qt.ItemFlag.ItemIsSelectable
            & ~Qt.ItemFlag.ItemIsEnabled
        )
        self.template_list.addItem(add_item)
        self.template_list.setItemWidget(add_item, add_widget)

        if selected_folder and not (self._editing_new or self._renaming_folder or self._renaming_template):
            self._select_item_by_path(selected_folder)
        self.template_list.verticalScrollBar().setValue(scroll_position)
        self.template_list.setUpdatesEnabled(True)
        self._refreshing = False
        if self._refresh_pending:
            self._refresh_pending = False
            QTimer.singleShot(0, self._execute_refresh)

    def _add_template_item(self, name: str, unsaved_names: set, indent: bool = False):
        """Add a template item to the list."""
        display_name = self._get_template_display_name(name)
        
        if name == self._renaming_template:
            item = QListWidgetItem()
            widget = TemplateListItem(
                display_name,
                editable=True,
                placeholder="filename.ext",
            )
            widget.name_edited.connect(
                lambda old, new, n=name: self._on_rename_confirmed(n, new)
            )
            widget.name_canceled.connect(lambda old: self._on_rename_canceled(name))
            widget.name_edit.setText(display_name)
            item.setData(ROLE_ITEM_TYPE, "template")
            item.setData(ROLE_ITEM_PATH, name)
            item.setSizeHint(widget.sizeHint())
            self._append_tree_item(item)
            self.template_list.setItemWidget(item, widget)
            self.template_list.setCurrentItem(item)
            self._focus_name_row(widget, "template", name)
        else:
            item = QListWidgetItem()
            widget = TemplateListItem(
                display_name,
            )
            # Ignore emitted display name; use full path captured from the list item.
            widget.rename_requested.connect(lambda _unused=None, n=name: self._start_rename_template(n))
            widget.delete_clicked.connect(lambda n=name: self._delete_template(n))
            if name in unsaved_names:
                widget.set_unsaved(True)
            item.setData(ROLE_ITEM_TYPE, "template")
            item.setData(ROLE_ITEM_PATH, name)
            item.setSizeHint(widget.sizeHint())
            self._append_tree_item(item)
            self.template_list.setItemWidget(item, widget)

            if name == self._current_template:
                self.template_list.setCurrentItem(item)

    def _on_search_text_changed(self, text: str):
        """Handle search box text changes (debounced)."""
        self._search_filter = text.lower().strip()
        if self._search_timer.isActive():
            self._search_timer.stop()
        self._search_timer.start()

    def _on_folder_toggled(self, folder: str, expanded: bool):
        """Handle folder expand/collapse."""
        self._folder_expanded[folder] = expanded
        self._toggle_tree_folder(folder, expanded)
        self._save_folder_states()

    def _select_item_by_path(self, path: str):
        """Select an item in the list by its path."""
        for i in range(self.template_list.count()):
            item = self.template_list.item(i)
            if item and item.data(ROLE_ITEM_PATH) == path:
                self.template_list.setCurrentItem(item)
                return

    def _save_folder_states(self):
        """Save folder expanded states to preferences."""
        library.set_preference("file_template_folders_expanded", dict(self._folder_expanded))

    def _restore_folder_states(self):
        """Restore folder expanded states from preferences."""
        saved_states = library.get_preference("file_template_folders_expanded", {})
        if not isinstance(saved_states, dict):
            return
        # Only restore states for folders that currently exist
        folders = library.list_file_template_folders()
        for folder in folders:
            if folder in saved_states:
                self._folder_expanded[folder] = saved_states[folder]

    def _start_rename_folder(self, folder: str):
        """Start renaming a folder."""
        self._renaming_folder = folder
        self.refresh_list()

    def _on_folder_rename_confirmed(self, old_name: str, new_name: str):
        self._renaming_folder = None
        if new_name:
            new_name = (PurePosixPath(old_name).parent / new_name).as_posix()
        if old_name != new_name and new_name:
            if not self._prepare_reference_refactor("folder", old_name, new_name):
                self.refresh_list()
                return
            names = set(library.get_file_templates_in_folder(old_name))
            names.update(name for name in self._drafts if name.startswith(f"{old_name}/"))
            try:
                renamed = library.rename_file_template_folder(old_name, new_name)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Unable to rename folder", str(exc))
                self.refresh_list()
                return
            if renamed:
                self._remap_folder_states(old_name, new_name)
                for name in names:
                    self._remap_template_state(name, new_name + name[len(old_name):])
                self._notify_reference_refactor("folder", old_name, new_name)
                self._save_folder_states()
                self.templates_changed.emit()
            else:
                QMessageBox.warning(self, "Unable to rename folder", "That name already exists or is invalid.")
        self.refresh_list()

    def _on_folder_rename_canceled(self, old_name: str):
        """Handle folder rename cancellation."""
        self._renaming_folder = None
        self.refresh_list()

    def _delete_folder(self, folder: str):
        """Delete a folder and all its contents."""
        templates_in_folder = library.get_file_templates_in_folder(folder)
        dialog = DeleteFolderConfirmationDialog(
            folder, len(templates_in_folder), parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        
        if not library.delete_file_template_folder(folder):
            return
        for name in list(self._drafts):
            if name.startswith(f"{folder}/"):
                self._drafts.pop(name, None)
        self._remap_folder_states(folder, None)
        self._save_folder_states()

        # Clear current template if it was in the deleted folder
        if self._current_template and self._current_template.startswith(f"{folder}/"):
            self._current_template = None
            self._has_unsaved_changes = False
            self._original_content = ""
            self._show_text_editor()
            self.editor.clear()
            self._set_template_reference()
        
        self.refresh_list()
        self.templates_changed.emit()

    def _generate_unique_folder_name(self, base_name: str) -> str:
        """Generate a unique folder name."""
        existing = set(library.list_file_template_folders())
        if base_name not in existing:
            return base_name
        index = 1
        while True:
            candidate = f"{base_name} ({index})"
            if candidate not in existing:
                return candidate
            index += 1

    def has_unsaved_changes(self) -> bool:
        return self._has_unsaved_changes or bool(self._drafts)

    def _stash_current_template(self):
        """Cache unsaved edits for the current file template."""
        if not self._current_template:
            return
        # Don't stash binary files
        if isinstance(self._original_content, bytes):
            return
        content = self.editor.toPlainText()
        if content != self._original_content:
            self._drafts[self._current_template] = content
        else:
            self._drafts.pop(self._current_template, None)

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent, QMimeData
        from PyQt6.QtGui import QDrag

        # Finder URLs dropped over search/editor areas import at the library root.
        # Keep ordinary text drags under the editor's native handling.
        if (hasattr(self, "editor") and obj in (self.search_box, self.editor, self.editor.viewport())
                and event.type() == QEvent.Type.DragLeave):
            self._clear_drag_hover()
        if (hasattr(self, "editor") and obj in (self.search_box, self.editor, self.editor.viewport())
                and event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)
                and event.mimeData().hasUrls()):
            if not self._accepts_drop(event.mimeData()):
                event.ignore()
            elif event.type() == QEvent.Type.Drop:
                position = self.template_list.viewport().mapFromGlobal(obj.mapToGlobal(event.position().toPoint()))
                self._import_dropped_urls(event, position)
            else:
                self._update_drag_hover(None, copy=True)
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
            return True

        # Handle keyboard events in search box
        if hasattr(self, 'search_box') and obj == self.search_box and event.type() == QEvent.Type.KeyPress:
            key = event.key()

            # Escape to clear search
            if key == Qt.Key.Key_Escape:
                self.search_box.clear()
                return True

            # Arrow keys to navigate template list
            elif key == Qt.Key.Key_Down:
                self._navigate_visible_row(1)
                return True

            elif key == Qt.Key.Key_Up:
                self._navigate_visible_row(-1)
                return True

            # Enter/Return to select template and load it
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                current = self.template_list.currentItem()
                if current:
                    item_type = current.data(ROLE_ITEM_TYPE)
                    if item_type == "template":
                        path = current.data(ROLE_ITEM_PATH)
                        if path:
                            if isinstance(self, ProjectTemplatesPanel):
                                self.template_selected.emit(path)
                            else:
                                self._load_template(path)
                return True

        if hasattr(self, 'template_list') and obj in (self.template_list, self.template_list.viewport()):
            if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
                if not self._accepts_drop(event.mimeData()):
                    event.ignore()
                    return True
            if event.type() == QEvent.Type.MouseButtonPress:
                self._remember_folder_press(event)
                self._mouse_click_in_progress = True
                if event.button() == Qt.MouseButton.LeftButton:
                    self._drag_start_pos = event.position().toPoint()
                    item = self.template_list.itemAt(self._drag_start_pos)
                    if item:
                        item_type = item.data(ROLE_ITEM_TYPE)
                        if item_type in ("template", "folder"):
                            self._drag_source_kind = item_type
                            self._drag_source_name = item.data(ROLE_ITEM_PATH)
                        else:
                            self._drag_source_name = None
                    else:
                        self._drag_source_name = None
                        
            elif event.type() == QEvent.Type.MouseMove:
                if self._drag_start_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
                    # Inline add controls are not draggable.
                    if self._drag_source_name is None:
                        return True
                    # Start after the system drag threshold.
                    distance = (event.position().toPoint() - self._drag_start_pos).manhattanLength()
                    if distance >= QApplication.startDragDistance():
                        self._folder_rename_press = None
                        self._start_drag()
                        return True
                        
            elif event.type() == QEvent.Type.MouseButtonDblClick:
                if self._handle_folder_double_click(event):
                    return True

            elif event.type() == QEvent.Type.MouseButtonRelease:
                self._drag_start_pos = None
                self._drag_source_name = None
                self._mouse_clear_timer.start(0)
                if getattr(self, "_folder_double_click_release", False):
                    self._folder_double_click_release = False
                    return True
                
            elif event.type() == QEvent.Type.DragEnter:
                if self._accepts_drop(event.mimeData()):
                    if event.mimeData().hasUrls() and not event.mimeData().hasFormat(self._template_mime):
                        self._drag_source_name = None
                        self._drag_source_kind = None
                        event.setDropAction(Qt.DropAction.CopyAction)
                        event.accept()
                    else:
                        event.acceptProposedAction()
                    return True
                    
            elif event.type() == QEvent.Type.DragMove:
                if self._accepts_drop(event.mimeData()):
                    drop_pos = event.position().toPoint()
                    target_item = self.template_list.itemAt(drop_pos)
                    copy = event.mimeData().hasUrls() and not event.mimeData().hasFormat(self._template_mime)
                    if copy:
                        self._drag_source_name = None
                        self._drag_source_kind = None
                    valid = self._update_drag_hover(target_item, copy=copy)
                    self._update_drag_autoscroll(drop_pos, copy=copy)
                    if not valid:
                        event.ignore()
                    elif copy:
                        event.setDropAction(Qt.DropAction.CopyAction)
                        event.accept()
                    else:
                        event.acceptProposedAction()
                    return True
                    
            elif event.type() == QEvent.Type.Drop:
                if self._accepts_drop(event.mimeData()):
                    self._clear_drag_hover()
                    self._handle_drop(event)
                    return True
                    
            elif event.type() == QEvent.Type.DragLeave:
                self._stop_drag_scroll()
                self._clear_drag_hover()
                    
            elif event.type() == QEvent.Type.FocusOut:
                self._folder_rename_press = None
                self._finalize_pending_click()
                
            elif event.type() == QEvent.Type.KeyPress:
                if self._pending_click_name or self._click_timer.isActive():
                    self._finalize_pending_click()
                key = event.key()

                if key == Qt.Key.Key_Down:
                    current_row = self.template_list.currentRow()
                    if current_row >= self.template_list.count() - 2:
                        return True
                elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                    if self._handle_tree_navigation(key):
                        return True
                elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    current = self.template_list.currentItem()
                    if current:
                        item_type = current.data(ROLE_ITEM_TYPE)
                        widget = self.template_list.itemWidget(current)
                        if item_type == "template" and isinstance(widget, TemplateListItem) and not widget._editable:
                            path = current.data(ROLE_ITEM_PATH)
                            if path:
                                self._renaming_template = path
                                self.refresh_list()
                                return True
                        elif item_type == "folder" and isinstance(widget, FolderListItem) and not widget._editable:
                            folder = current.data(ROLE_ITEM_PATH)
                            if folder:
                                self._start_rename_folder(folder)
                                return True
        return super().eventFilter(obj, event)


    def _on_current_item_changed(self, current, previous):
        if self._refreshing or current is None:
            return
        if self._mouse_click_in_progress or self._pending_click_name or self._click_timer.isActive():
            return
        
        item_type = current.data(ROLE_ITEM_TYPE)
        if item_type != "template":
            return
            
        path = current.data(ROLE_ITEM_PATH)
        widget = self.template_list.itemWidget(current)
        if isinstance(widget, TemplateListItem):
            if path and not widget._editable and path != self._current_template:
                self._load_template(path)

    def _clear_mouse_click_flag(self):
        self._mouse_click_in_progress = False

    def _finalize_pending_click(self):
        self._click_timer.stop()
        if getattr(self, "_pending_click_type", None) == "folder":
            self._process_single_click_folder()
        else:
            self._process_single_click()
        self._mouse_click_in_progress = False

    def _show_context_menu(self, pos):
        item = self.template_list.itemAt(pos)
        if item is None or item.data(ROLE_ITEM_TYPE) == "add_button":
            self._show_root_context_menu(pos)
            return
        
        item_type = item.data(ROLE_ITEM_TYPE)
        item_path = item.data(ROLE_ITEM_PATH)
        widget = self.template_list.itemWidget(item)
        
        if item_type == "folder":
            if not isinstance(widget, FolderListItem) or widget._editable:
                return
            self.template_list.setCurrentItem(item)
            menu = QMenu(self)
            new_template_action = menu.addAction("New Template")
            new_folder_action = menu.addAction("New Folder")
            generate_folder_action = menu.addAction("Generate this folder")
            menu.addSeparator()
            rename_action = menu.addAction("Rename")
            show_action = menu.addAction("Show in Finder")
            menu.addSeparator()
            delete_action = menu.addAction("Delete")
            action = menu.exec(self.template_list.viewport().mapToGlobal(pos))
            if action == new_template_action:
                self._create_new_template(folder=item_path)
            elif action == new_folder_action:
                self._create_new_folder(parent=item_path)
            elif action == generate_folder_action:
                self._generate_folder(item_path)
            elif action == rename_action:
                self._start_rename_folder(item_path)
            elif action == show_action:
                folder_path = library.get_file_templates_dir() / item_path
                if folder_path.exists():
                    if sys.platform == "darwin":
                        subprocess.run(["open", "-R", str(folder_path)])
                    else:
                        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder_path)))
            elif action == delete_action:
                self._delete_folder(item_path)
            return
            
        if item_type != "template":
            return
        if not isinstance(widget, TemplateListItem) or widget._editable:
            return
        if not item_path:
            return
        content = library.get_file_template(item_path)
        if content is None:
            return
        self.template_list.setCurrentItem(item)
        menu = QMenu(self)
        rename_action = menu.addAction("Rename")
        duplicate_action = menu.addAction("Duplicate")
        generate_action = menu.addAction("Generate this file")
        menu.addSeparator()

        # Add move options
        folder = self._get_template_folder(item_path)
        folders = library.list_file_template_folders()
        if folder or folders:
            move_menu = menu.addMenu("Move to")
            if folder:
                move_root_action = move_menu.addAction("Root")
            else:
                move_root_action = None
            for f in folders:
                if f != folder:
                    move_menu.addAction(f)
        else:
            move_menu = None
            move_root_action = None
        
        show_action = menu.addAction("Show in Finder")
        menu.addSeparator()
        delete_action = menu.addAction("Delete")
        action = menu.exec(self.template_list.viewport().mapToGlobal(pos))
        if action == rename_action:
            self._start_rename_template(item_path)
        elif action == duplicate_action:
            self._duplicate_template(item_path)
        elif action == generate_action:
            self._generate_file_from_template(item_path, content)
        elif action == show_action:
            self._show_in_finder(item_path)
        elif action == delete_action:
            self._delete_template(item_path)
        elif move_menu and action:
            if action == move_root_action:
                self._move_template(item_path, None)
            elif action.text() in folders:
                self._move_template(item_path, action.text())

    def _start_rename_template(self, name: str):
        self._click_timer.stop()
        self._pending_click_name = None
        self._renaming_template = name
        self.refresh_list()

    def _duplicate_template(self, name: str):
        content = library.get_file_template(name)
        if content is None:
            return
        new_name = self._next_available_template_name(name)
        try:
            library.save_file_template(new_name, content)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Unable to duplicate template", str(exc))
            return
        self._load_template(new_name)
        self._renaming_template = new_name
        self._pending_click_name = None
        self._click_timer.stop()
        parent = self._get_template_folder(new_name)
        if parent:
            self._expand_folder_ancestors(parent)
        self.refresh_list(immediate=True)
        self.templates_changed.emit()

    def _generate_file_from_template(self, name: str, content: str | bytes):
        """Request generation using the visible edit or cached draft when present."""
        if self._current_template == name and not isinstance(content, bytes):
            content = self.editor.toPlainText()
        else:
            content = self._drafts.get(name, content)
        self.generate_file_requested.emit(name, content)

    def _generate_folder(self, folder_name: str):
        """Generate hierarchy and binary files through the background generation job."""
        from PyQt6.QtWidgets import QFileDialog

        parent_window = self.window()
        if not hasattr(parent_window, "_generate_from_data"):
            return
        output_dir = QFileDialog.getExistingDirectory(
            self, f"Select Output Directory for '{folder_name}' Templates",
            str(library.get_project_generation_dir()),
        )
        if output_dir:
            parent_window._generate_from_data([{"folder_template": folder_name}], Path(output_dir))

    def _show_in_finder(self, name: str):
        path = None
        if name:
            path = library.get_file_template_path(name)
        if not path:
            path = library.get_file_templates_dir()
        if not path.exists():
            QMessageBox.warning(self, "File Not Found", "Could not find file templates.")
            return
        if sys.platform == "darwin":
            if path.is_file():
                subprocess.run(["open", "-R", str(path)])
            else:
                subprocess.run(["open", str(path)])
        else:
            target = path.parent if path.is_file() else path
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _on_item_clicked(self, item: QListWidgetItem):
        item_type = item.data(ROLE_ITEM_TYPE)
        item_path = item.data(ROLE_ITEM_PATH)
        widget = self.template_list.itemWidget(item)

        if item_type == "folder" and isinstance(widget, FolderListItem) and not widget._editable:
            if item_path:
                self._pending_click_type = "folder"
                self._pending_click_name = item_path
                self._pending_click_type = item_type
                if self._click_timer.receivers(self._click_timer.timeout) > 0:
                    self._click_timer.timeout.disconnect()
                self._click_timer.timeout.connect(self._process_single_click_folder)
                self._click_timer.setInterval(Timing.FOLDER_CLICK_DEBOUNCE_MS)
                self._click_timer.start()
        elif item_type == "template" and isinstance(widget, TemplateListItem):
            if item_path and not widget._editable:
                if item_path == self._current_template:
                    return
                self._pending_click_name = item_path
                self._pending_click_type = item_type
                if self._click_timer.receivers(self._click_timer.timeout) > 0:
                    self._click_timer.timeout.disconnect()
                self._click_timer.timeout.connect(self._process_single_click)
                self._click_timer.setInterval(Timing.CLICK_DEBOUNCE_MS)
                self._click_timer.start()

    def _process_single_click(self):
        name = self._pending_click_name
        self._pending_click_name = None
        if name:
            self._load_template(name)

    def _process_single_click_folder(self):
        # Refreshing rows can deliver FocusOut synchronously on macOS. Consume
        # the pending click first so focus handling cannot toggle it again.
        folder = self._pending_click_name
        self._pending_click_name = None
        if folder:
            expanded = self._folder_expanded.get(folder, True)
            self._on_folder_toggled(folder, not expanded)

    def _on_item_double_clicked(self, item: QListWidgetItem):
        self._click_timer.stop()
        self._pending_click_name = None

        item_type = item.data(ROLE_ITEM_TYPE)
        item_path = item.data(ROLE_ITEM_PATH)
        widget = self.template_list.itemWidget(item)

        # Folder double-clicks are checked by the viewport timing handler.
        if item_type == "template" and isinstance(widget, TemplateListItem) and not widget._editable:
            if item_path:
                self._renaming_template = item_path
                self.refresh_list()

    def _load_template(self, name: str):
        """Load a file template by name."""
        self._stash_current_template()
        content = library.get_file_template(name)
        if content is not None:
            self._show_text_editor()
            self.editor.set_filename(name)
            self.editor.setPlaceholderText("Template content\nSupports {mp:Token} syntax...")
            # Check if content is bytes (binary file)
            if isinstance(content, bytes):
                # For binary files, show info text and make read-only
                self._current_template = name
                self._original_content = content
                self._has_unsaved_changes = False

                # Show file size
                size_kb = len(content) / 1024
                if size_kb < 1:
                    size_str = f"{len(content)} bytes"
                elif size_kb < 1024:
                    size_str = f"{size_kb:.1f} KB"
                else:
                    size_str = f"{size_kb / 1024:.1f} MB"

                # Display info text as placeholder (grayed out)
                info_text = f"{name}\n{size_str}\n\nBinary file - cannot be edited as text"
                self.editor.blockSignals(True)
                self.editor.clear()  # Clear content so placeholder shows
                self.editor.setPlaceholderText(info_text)
                self.editor.setReadOnly(True)  # Make read-only for binary files
                self.editor.blockSignals(False)
                self._reset_editor_scroll()
                self._set_template_reference(name)
                if self.media_preview.supports_file(name):
                    self.media_preview.set_content(name, content)
                    self._editor_stack.setCurrentWidget(self.media_preview)
                self.refresh_list()  # Update list to show correct state
            else:
                # Text file - load normally
                draft = self._drafts.get(name)
                editor_content = draft if draft is not None else content
                self._current_template = name
                self._original_content = content
                self._has_unsaved_changes = editor_content != content
                self.editor.blockSignals(True)
                self.editor.setReadOnly(False)  # Ensure editor is editable for text files
                self.editor.setPlainText(editor_content)
                self.editor.blockSignals(False)
                self._reset_editor_scroll()
                self._set_template_reference(name)
                self.refresh_list()

    def _create_new_template(self, folder: str = None):
        self._stash_current_template()
        self._current_template = None
        self._has_unsaved_changes = False
        self._original_content = ""
        self._editing_new = True
        self._new_template_folder = folder
        self._renaming_template = None
        self._draft_name_seed = ""
        # Reveal the entire parent path when creating inside nested folders.
        if folder:
            self._expand_folder_ancestors(folder)
        self._show_text_editor()
        self.editor.setReadOnly(False)
        self.editor.set_filename("")
        self.editor.setPlaceholderText("Template content\nSupports {mp:Token} syntax...")
        self.editor.clear()
        self._reset_editor_scroll()
        self._set_template_reference()
        self.refresh_list()

    def _on_new_name_confirmed(self, old_name: str, new_name: str):
        if self._refreshing:
            return
        self._draft_name_seed = ""
        name = new_name.strip()
        
        # Prepend folder path if creating in a folder
        if self._new_template_folder:
            name = f"{self._new_template_folder}/{name}"
        
        if library._template_path_from_name(name) is None:
            QMessageBox.warning(self, "Invalid template name", "Use a relative name without '..' or an absolute path.")
            self.refresh_list()
            return

        if name in library.list_file_template_names():
            decision = self._prompt_template_name_conflict(name)
            if decision == "cancel":
                self._editing_new = False
                self._new_template_folder = None
                self.refresh_list()
                self.template_list.setFocus()
                return
            if decision == "keep":
                name = self._next_available_template_name(name)
        self._editing_new = False
        self._new_template_folder = None
        self._current_template = name
        self.editor.set_filename(name)
        self._save_template()
        self.template_list.setFocus()

    def _on_new_name_canceled(self, old_name: str):
        self._editing_new = False
        self._new_template_folder = None
        self.refresh_list()

    def _on_rename_confirmed(self, old_name: str, new_name: str):
        self._renaming_template = None
        new_basename = new_name.strip()
        if not new_basename:
            self.refresh_list()
            self.template_list.setFocus()
            return
        
        # Preserve folder path when renaming
        old_folder = self._get_template_folder(old_name)
        if old_folder:
            full_new_name = f"{old_folder}/{new_basename}"
        else:
            full_new_name = new_basename
        
        old_display = self._get_template_display_name(old_name)
        if old_display == new_basename:
            self.refresh_list()
            self.template_list.setFocus()
            return
            
        if not self._prepare_reference_refactor("file", old_name, full_new_name):
            self.refresh_list()
            return
        try:
            renamed = library.rename_file_template(old_name, full_new_name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Unable to rename template", str(exc))
            self.refresh_list()
            return
        if renamed:
            self._remap_template_state(old_name, full_new_name)
            self._notify_reference_refactor("file", old_name, full_new_name)
        else:
            QMessageBox.warning(self, "Unable to rename template", "That name already exists or is invalid.")
        self.refresh_list()
        self.template_list.setFocus()
        self.templates_changed.emit()

    def _on_rename_canceled(self, old_name: str):
        self._renaming_template = None
        self.refresh_list()
        self.template_list.setFocus()

    def _next_available_template_name(self, name: str) -> str:
        path = PurePosixPath(name)
        parent = path.parent if path.parent != PurePosixPath(".") else PurePosixPath("")
        stem = path.stem
        suffix = path.suffix
        existing = set(library.list_file_template_names())
        index = 1
        while True:
            candidate_name = f"{stem} ({index}){suffix}"
            if parent != PurePosixPath(""):
                candidate = (parent / candidate_name).as_posix()
            else:
                candidate = candidate_name
            if candidate not in existing:
                return candidate
            index += 1

    def _prompt_template_name_conflict(self, name: str) -> str:
        dialog = NameConflictDialog(name, "Template", self)
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted:
            return dialog.choice
        return "cancel"

    def _track_unsaved_changes(self):
        # Don't track changes for binary files
        if isinstance(self._original_content, bytes):
            return

        content = self.editor.toPlainText()
        if not content:
            self._reset_editor_scroll()
        self.mark_unsaved_changes(content)

    def _save_template(self):
        """Persist the current file template to disk."""
        if not self._current_template or isinstance(self._original_content, bytes):
            return
        content = self.editor.toPlainText()
        library.save_file_template(self._current_template, content)
        self._original_content = content
        self._has_unsaved_changes = False
        self._drafts.pop(self._current_template, None)
        self._set_template_reference(self._current_template)
        self.refresh_list()
        self.templates_changed.emit()

    def save_current_template(self):
        self._save_template()

    def set_current_template_state(self, name: str, saved_content: str, editor_content: str):
        self._current_template = name
        self._original_content = saved_content
        self._has_unsaved_changes = editor_content != saved_content
        self._editing_new = False
        self._renaming_template = None
        self.editor.blockSignals(True)
        self._show_text_editor()
        self.editor.setReadOnly(False)
        self.editor.set_filename(name)
        self.editor.setPlaceholderText("Template content\nSupports {mp:Token} syntax...")
        self.editor.setPlainText(editor_content)
        self.editor.blockSignals(False)
        self._reset_editor_scroll()
        self._set_template_reference(name)
        if editor_content != saved_content:
            self._drafts[name] = editor_content
        else:
            self._drafts.pop(name, None)
        self.refresh_list()

    def clear_current_template_state(self):
        if self._current_template:
            self._drafts.pop(self._current_template, None)
        self._current_template = None
        self._has_unsaved_changes = False
        self._original_content = ""
        self.editor.setReadOnly(False)
        self.editor.set_filename("")
        self.editor.setPlaceholderText("Template content\nSupports {mp:Token} syntax...")
        self._show_text_editor()
        self.editor.clear()
        self._reset_editor_scroll()
        self._set_template_reference()
        self.refresh_list()

    def clear_all_state(self):
        """Clear all file template state and drafts."""
        self._drafts.clear()
        self._current_template = None
        self._has_unsaved_changes = False
        self._original_content = ""
        self._editing_new = False
        self._renaming_template = None
        self.editor.setReadOnly(False)
        self.editor.set_filename("")
        self.editor.setPlaceholderText("Template content\nSupports {mp:Token} syntax...")
        self._show_text_editor()
        self.editor.clear()
        self._reset_editor_scroll()
        self._set_template_reference()
        self.refresh_list()

    def mark_unsaved_changes(self, current_content: str):
        """Update unsaved state based on editor content."""
        # Don't mark binary files as changed
        if isinstance(self._original_content, bytes):
            has_changes = False
        else:
            has_changes = current_content != self._original_content

        if has_changes != self._has_unsaved_changes:
            self._has_unsaved_changes = has_changes
            self._update_unsaved_indicator()

    def is_current_template(self, name: str) -> bool:
        return self._current_template == name

    def save_all_unsaved(self):
        """Persist all cached file template drafts to disk."""
        changed = False
        if self._current_template and self._has_unsaved_changes:
            self._drafts[self._current_template] = self.editor.toPlainText()
        for name, content in list(self._drafts.items()):
            library.save_file_template(name, content)
            changed = True
            if name == self._current_template:
                self._original_content = content
                self._has_unsaved_changes = False
                self._set_template_reference(name)
            self._drafts.pop(name, None)
        self.refresh_list()
        if changed:
            self.templates_changed.emit()

    def _delete_template(self, name: str):
        """Delete a file template with confirmation dialog and slide animation."""
        # Show confirmation dialog
        display_name = self._get_template_display_name(name)
        dialog = DeleteConfirmationDialog(display_name, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        if dialog.choice != DeleteConfirmationDialog.Choice.DELETE:
            return

        for i in range(self.template_list.count()):
            item = self.template_list.item(i)
            item_path = item.data(ROLE_ITEM_PATH)
            widget = self.template_list.itemWidget(item)
            if isinstance(widget, TemplateListItem) and item_path == name:
                start_pos = widget.pos()
                end_pos = QPoint(-widget.width(), start_pos.y())

                animation = QPropertyAnimation(widget, b"pos")
                animation.setDuration(200)
                animation.setStartValue(start_pos)
                animation.setEndValue(end_pos)
                animation.setEasingCurve(QEasingCurve.Type.InQuad)

                def on_finished(template_name=name):
                    self.template_delete_requested.emit(template_name)
                    library.delete_file_template(template_name)
                    self._drafts.pop(template_name, None)
                    if template_name == self._current_template:
                        self._current_template = None
                        self._has_unsaved_changes = False
                        self._original_content = ""
                        self._show_text_editor()
                        self.editor.clear()
                        self._set_template_reference()
                    self.refresh_list()
                    self.templates_changed.emit()

                animation.finished.connect(on_finished)
                animation.start()
                widget._delete_animation = animation
                return

        self.template_delete_requested.emit(name)
        library.delete_file_template(name)
        self._drafts.pop(name, None)
        if name == self._current_template:
            self._current_template = None
            self._has_unsaved_changes = False
            self._original_content = ""
            self._show_text_editor()
            self.editor.clear()
            self._set_template_reference()
        self.refresh_list()
        self.templates_changed.emit()

    def _insert_reference(self):
        if self._current_template:
            self.insert_reference.emit(self._current_template)


class CustomTokensPanel(QFrame):
    """Custom tokens list and editor panel."""

    tokens_changed = pyqtSignal()
    token_action = pyqtSignal(str, str, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("customTokensPanel")
        self.setProperty("class", "panel")

        self._current_token = None
        self._has_unsaved_changes = False
        self._original_value = ""
        self._original_type = "text"
        self._drafts = {}
        self._editing_new = False
        self._renaming_token = None
        self._refreshing = False
        self._refresh_pending = False
        self._click_timer = QTimer()
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(Timing.CLICK_DEBOUNCE_MS)
        self._pending_click_name = None
        self._mouse_click_in_progress = False
        self._mouse_clear_timer = QTimer()
        self._mouse_clear_timer.setSingleShot(True)
        self._mouse_clear_timer.timeout.connect(self._clear_mouse_click_flag)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self._header_label = QLabel("Custom tokens", self)
        self._header_label.setProperty("class", "panelHeader")
        self._header_label.setToolTip("Global tokens available across all projects")
        self._header_label.hide()

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter = splitter
        splitter.setChildrenCollapsible(False)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(8)

        self.token_list = QListWidget()
        self.token_list.setMinimumWidth(160)
        self.token_list.itemClicked.connect(self._on_item_clicked)
        self.token_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.token_list.currentItemChanged.connect(self._on_current_item_changed)
        self.token_list.installEventFilter(self)
        self.token_list.viewport().installEventFilter(self)
        self.token_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.token_list.customContextMenuRequested.connect(self._show_context_menu)
        left_layout.addWidget(self.token_list, 1)

        splitter.addWidget(left_widget)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        self.editor = CodeEditor(
            indent_size=4,
            placeholder="Token value",
        )
        self.editor.setMinimumWidth(160)
        self.editor.textChanged.connect(self._track_unsaved_changes)
        right_layout.addWidget(self.editor, 1)

        footer_layout = QHBoxLayout()
        self.reference_label = QLabel("Reference: {mp:<name>}")
        self.reference_label.setProperty("class", "reference")
        footer_layout.addWidget(self.reference_label)
        footer_layout.addStretch()

        toggle_label = QLabel("Python token")
        toggle_label.setToolTip(
            "Single line = expression, multi-line = block."
        )
        footer_layout.addWidget(toggle_label)

        self.python_toggle = ToggleSwitch(checked=False)
        self.python_toggle.setToolTip(
            "Use Python for this token. Single line = expression, multi-line = block."
        )
        self.python_toggle.toggled.connect(self._on_python_toggled)
        footer_layout.addWidget(self.python_toggle)

        right_layout.addLayout(footer_layout)
        splitter.addWidget(right_widget)

        splitter.setSizes([200, 420])
        layout.addWidget(splitter, 1)

        self._token_count = 0
        self._apply_python_mode(False)
        self.refresh_list()

    def has_tokens(self) -> bool:
        """Return True when the list has real token rows."""
        return self._token_count > 0

    def set_dark_mode(self, dark_mode: bool):
        self.editor.set_dark_mode(dark_mode)

    def apply_font_size(self, size: int):
        """Apply the font size to the code editor."""
        from ..styles import get_code_font
        self.editor.setFont(get_code_font(size))

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if obj in (self.token_list, self.token_list.viewport()):
            if event.type() == QEvent.Type.MouseButtonPress:
                self._mouse_click_in_progress = True
            elif event.type() in (QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
                self._mouse_clear_timer.start(0)
            elif event.type() == QEvent.Type.FocusOut:
                self._finalize_pending_click()
            elif event.type() == QEvent.Type.KeyPress:
                if self._pending_click_name or self._click_timer.isActive():
                    self._finalize_pending_click()
                key = event.key()

                if key == Qt.Key.Key_Down:
                    current_row = self.token_list.currentRow()
                    if current_row >= self.token_list.count() - 2:
                        return True
                elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    current = self.token_list.currentItem()
                    if current:
                        widget = self.token_list.itemWidget(current)
                        if isinstance(widget, TemplateListItem) and not widget._editable:
                            name = widget.get_name()
                            if name:
                                self._renaming_token = name
                                self.refresh_list()
                                return True
                elif key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
                    current = self.token_list.currentItem()
                    if current:
                        widget = self.token_list.itemWidget(current)
                        if isinstance(widget, TemplateListItem) and not widget._editable:
                            name = widget.get_name()
                            if name:
                                self._delete_token(name)
                                return True
        return super().eventFilter(obj, event)

    def _current_state(self) -> dict:
        return {
            "type": "python" if self.python_toggle.isChecked() else "text",
            "value": self.editor.toPlainText(),
        }

    def _apply_python_mode(self, is_python: bool):
        self.editor.set_highlighter(PythonHighlighter if is_python else None)
        if is_python:
            self.editor.setPlaceholderText(
                """# Single-line expression:
context["title"].lower().replace(" ", "-")

# Multi-line block (set result or print):
words = context["description"].split()
result = "-".join(words)
                """)
        else:
            self.editor.setPlaceholderText("Token value")

    def _on_python_toggled(self, checked: bool):
        self._apply_python_mode(checked)
        self._track_unsaved_changes()

    def _reset_editor_scroll(self):
        self.editor.horizontalScrollBar().setValue(0)
        self.editor.verticalScrollBar().setValue(0)

    def refresh_list(self):
        if self._refreshing:
            self._refresh_pending = True
            return
        self._refreshing = True
        self.token_list.clear()
        tokens = library.load_custom_tokens()
        token_names = sorted(tokens.keys(), key=lambda name: name.lower())
        self._token_count = len(token_names)
        unsaved_names = set(self._drafts.keys())
        if self._has_unsaved_changes and self._current_token:
            unsaved_names.add(self._current_token)

        for name in token_names:
            if name == self._renaming_token:
                item = QListWidgetItem()
                widget = TemplateListItem(
                    name,
                    editable=True,
                    placeholder="TokenName",
                )
                widget.name_edited.connect(self._on_rename_confirmed)
                widget.name_canceled.connect(self._on_rename_canceled)
                widget.name_edit.setText(name)
                item.setSizeHint(widget.sizeHint())
                self.token_list.addItem(item)
                self.token_list.setItemWidget(item, widget)
                self.token_list.setCurrentItem(item)
                widget.focus_edit()
            else:
                token_state = None
                if name == self._current_token and self._has_unsaved_changes:
                    token_state = self._current_state()
                if token_state is None:
                    token_state = self._drafts.get(name) or tokens.get(name, {})
                token_type = token_state.get("type", "text")
                badge_text = "py" if token_type == "python" else ""
                item = QListWidgetItem()
                widget = TemplateListItem(
                    name,
                    badge_text=badge_text,
                    badge_tooltip="Python token" if badge_text else "",
                )
                widget.rename_requested.connect(self._start_rename_token)
                widget.delete_clicked.connect(self._delete_token)
                if name in unsaved_names:
                    widget.set_unsaved(True)
                item.setSizeHint(widget.sizeHint())
                self.token_list.addItem(item)
                self.token_list.setItemWidget(item, widget)

                if name == self._current_token:
                    self.token_list.setCurrentItem(item)

        if self._editing_new:
            item = QListWidgetItem()
            widget = TemplateListItem(
                "",
                editable=True,
                placeholder="TokenName",
            )
            widget.name_edited.connect(self._on_new_name_confirmed)
            widget.name_canceled.connect(self._on_new_name_canceled)
            item.setSizeHint(widget.sizeHint())
            self.token_list.addItem(item)
            self.token_list.setItemWidget(item, widget)
            self.token_list.setCurrentItem(item)
            widget.focus_edit()

        add_item = QListWidgetItem()
        add_widget = AddTemplateButton(show_folder_button=False)
        add_widget.clicked.connect(self._create_new_token)
        add_item.setSizeHint(QSize(0, add_widget.sizeHint().height()))
        add_item.setFlags(
            add_item.flags()
            & ~Qt.ItemFlag.ItemIsSelectable
            & ~Qt.ItemFlag.ItemIsEnabled
        )
        self.token_list.addItem(add_item)
        self.token_list.setItemWidget(add_item, add_widget)

        self._refreshing = False
        if self._refresh_pending:
            self._refresh_pending = False
            QTimer.singleShot(0, self.refresh_list)

    def _clear_mouse_click_flag(self):
        self._mouse_click_in_progress = False

    def _finalize_pending_click(self):
        if self._click_timer.isActive():
            self._click_timer.stop()
        self._process_single_click()
        self._mouse_click_in_progress = False

    def _on_current_item_changed(self, current, previous):
        if self._refreshing or current is None:
            return
        if self._mouse_click_in_progress or self._pending_click_name or self._click_timer.isActive():
            return
        widget = self.token_list.itemWidget(current)
        if isinstance(widget, TemplateListItem):
            name = widget.get_name()
            if name and not widget._editable and name != self._current_token:
                self._load_token(name)

    def _on_item_clicked(self, item: QListWidgetItem):
        widget = self.token_list.itemWidget(item)
        if isinstance(widget, TemplateListItem):
            name = widget.get_name()
            if name and not widget._editable:
                if name == self._current_token:
                    return
                self._pending_click_name = name
                if self._click_timer.receivers(self._click_timer.timeout) > 0:
                    self._click_timer.timeout.disconnect()
                self._click_timer.timeout.connect(self._process_single_click)
                self._click_timer.start()

    def _process_single_click(self):
        name = self._pending_click_name
        self._pending_click_name = None
        if name:
            self._load_token(name)

    def _on_item_double_clicked(self, item: QListWidgetItem):
        self._click_timer.stop()
        self._pending_click_name = None

        widget = self.token_list.itemWidget(item)
        if isinstance(widget, TemplateListItem) and not widget._editable:
            name = widget.get_name()
            if name:
                self._renaming_token = name
                self.refresh_list()

    def _show_context_menu(self, pos):
        item = self.token_list.itemAt(pos)
        if item is None:
            return
        widget = self.token_list.itemWidget(item)
        if not isinstance(widget, TemplateListItem) or widget._editable:
            return
        name = widget.get_name()
        if not name:
            return
        self.token_list.setCurrentItem(item)
        menu = QMenu(self)
        rename_action = menu.addAction("Rename")
        duplicate_action = menu.addAction("Duplicate")
        menu.addSeparator()
        delete_action = menu.addAction("Delete")
        action = menu.exec(self.token_list.viewport().mapToGlobal(pos))
        if action == rename_action:
            self._start_rename_token(name)
        elif action == duplicate_action:
            self._duplicate_token(name)
        elif action == delete_action:
            self._delete_token(name)

    def _start_rename_token(self, name: str):
        self._click_timer.stop()
        self._pending_click_name = None
        self._renaming_token = name
        self.refresh_list()

    def _duplicate_token(self, name: str):
        tokens = library.load_custom_tokens()
        token = tokens.get(name)
        if not token:
            return
        new_name = self._next_available_token_name(name, set(tokens.keys()))
        library.update_custom_token(new_name, token.get("value", ""), token.get("type", "text"))
        self._drafts.pop(new_name, None)
        self._current_token = new_name
        self._original_value = token.get("value", "")
        self._original_type = token.get("type", "text")
        self._has_unsaved_changes = False
        self._set_editor_state(self._original_type, self._original_value)
        self.reference_label.setText(f"Reference: {{mp:{new_name}}}")
        self.refresh_list()
        self.tokens_changed.emit()
        self.token_action.emit("add", new_name, None, token)

    def _stash_current_token(self):
        if not self._current_token:
            return
        current_state = self._current_state()
        if (
            current_state["value"] != self._original_value
            or current_state["type"] != self._original_type
        ):
            self._drafts[self._current_token] = current_state
        else:
            self._drafts.pop(self._current_token, None)

    def _set_editor_state(self, token_type: str, value: str):
        self.python_toggle.blockSignals(True)
        self.editor.blockSignals(True)
        is_python = token_type == "python"
        self.python_toggle.setChecked(is_python)
        self._apply_python_mode(is_python)
        self.editor.setPlainText(value)
        self.editor.blockSignals(False)
        self.python_toggle.blockSignals(False)
        self._reset_editor_scroll()

    def _load_token(self, name: str):
        self._stash_current_token()
        tokens = library.load_custom_tokens()
        token = tokens.get(name)
        if token is None:
            return
        draft = self._drafts.get(name)
        token_type = token.get("type", "text")
        value = token.get("value", "")
        editor_value = draft["value"] if draft else value
        editor_type = draft["type"] if draft else token_type

        self._current_token = name
        self._original_value = value
        self._original_type = token_type
        self._has_unsaved_changes = (
            editor_value != value or editor_type != token_type
        )
        self._set_editor_state(editor_type, editor_value)
        self.reference_label.setText(f"Reference: {{mp:{name}}}")
        self.refresh_list()

    def _create_new_token(self):
        self._stash_current_token()
        self._current_token = None
        self._has_unsaved_changes = False
        self._original_value = ""
        self._original_type = "text"
        self._editing_new = True
        self._renaming_token = None
        self._set_editor_state("text", "")
        self.reference_label.setText("Reference: {mp:<name>}")
        self.refresh_list()

    def _on_new_name_confirmed(self, old_name: str, new_name: str):
        name = new_name.strip()
        tokens = library.load_custom_tokens()
        if name in tokens:
            decision = self._prompt_token_name_conflict(name)
            if decision == "cancel":
                self._editing_new = False
                self.refresh_list()
                self.token_list.setFocus()
                return
            if decision == "keep":
                name = self._next_available_token_name(name, set(tokens.keys()))
        self._editing_new = False
        self._current_token = name
        self._save_token()
        self.token_list.setFocus()

    def _on_new_name_canceled(self, old_name: str):
        self._editing_new = False
        self.refresh_list()

    def _on_rename_confirmed(self, old_name: str, new_name: str):
        self._renaming_token = None
        name = new_name.strip()
        if old_name != name and name:
            tokens = library.load_custom_tokens()
            if name in tokens:
                decision = self._prompt_token_name_conflict(name)
                if decision == "cancel":
                    self.refresh_list()
                    self.token_list.setFocus()
                    return
                if decision == "keep":
                    name = self._next_available_token_name(name, set(tokens.keys()))
            token_data = tokens.pop(old_name, None)
            if token_data is not None:
                tokens[name] = token_data
                library.save_custom_tokens(tokens)
                if self._current_token == old_name:
                    self._current_token = name
                    self.reference_label.setText(f"Reference: {{mp:{name}}}")
                if old_name in self._drafts:
                    self._drafts[name] = self._drafts.pop(old_name)
                if self._current_token == name:
                    self._original_value = token_data.get("value", "")
                    self._original_type = token_data.get("type", "text")
                    self._has_unsaved_changes = (
                        self._current_state()["value"] != self._original_value
                        or self._current_state()["type"] != self._original_type
                    )
                self.tokens_changed.emit()
        self.refresh_list()
        self.token_list.setFocus()

    def _on_rename_canceled(self, old_name: str):
        self._renaming_token = None
        self.refresh_list()
        self.token_list.setFocus()

    def _next_available_token_name(self, name: str, existing: set[str]) -> str:
        index = 1
        candidate = name
        while candidate in existing:
            candidate = f"{name} ({index})"
            index += 1
        return candidate

    def _prompt_token_name_conflict(self, name: str) -> str:
        dialog = NameConflictDialog(name, "Token", self)
        result = dialog.exec()
        if result == QDialog.DialogCode.Accepted:
            return dialog.choice
        return "cancel"

    def _track_unsaved_changes(self):
        if not self._current_token:
            return
        content = self.editor.toPlainText()
        if not content:
            self._reset_editor_scroll()
        self.mark_unsaved_changes(self._current_state())

    def mark_unsaved_changes(self, current_state: dict):
        has_changes = (
            current_state["value"] != self._original_value
            or current_state["type"] != self._original_type
        )
        self._has_unsaved_changes = has_changes
        for index in range(self.token_list.count()):
            widget = self.token_list.itemWidget(self.token_list.item(index))
            if isinstance(widget, TemplateListItem) and widget._name == self._current_token:
                widget.set_unsaved(has_changes)
                is_python = current_state["type"] == "python"
                widget.badge_label.setText("py" if is_python else "")
                widget.badge_label.setVisible(is_python)
                break

    def _save_token(self):
        if not self._current_token:
            return
        current_state = self._current_state()
        tokens = library.load_custom_tokens()
        old_token = tokens.get(self._current_token)
        library.update_custom_token(
            self._current_token,
            current_state["value"],
            current_state["type"],
        )
        new_token = {
            "type": current_state["type"],
            "value": current_state["value"],
        }
        self._original_value = current_state["value"]
        self._original_type = current_state["type"]
        self._has_unsaved_changes = False
        self._drafts.pop(self._current_token, None)
        self.reference_label.setText(f"Reference: {{mp:{self._current_token}}}")
        self.refresh_list()
        if old_token != new_token:
            action = "add" if old_token is None else "update"
            self.tokens_changed.emit()
            self.token_action.emit(action, self._current_token, old_token, new_token)

    def save_current_token(self):
        self._save_token()

    def save_all_unsaved(self):
        if self._current_token and self._has_unsaved_changes:
            self._drafts[self._current_token] = self._current_state()
        if not self._drafts:
            return
        tokens = library.load_custom_tokens()
        changed = False
        for name, state in list(self._drafts.items()):
            old_token = tokens.get(name)
            tokens[name] = {
                "type": state.get("type", "text"),
                "value": state.get("value", ""),
            }
            if old_token != tokens[name]:
                changed = True
            if name == self._current_token:
                self._original_value = state.get("value", "")
                self._original_type = state.get("type", "text")
                self._has_unsaved_changes = False
            self._drafts.pop(name, None)
        if changed:
            library.save_custom_tokens(tokens)
            self.tokens_changed.emit()
        self.refresh_list()

    def has_unsaved_changes(self) -> bool:
        return self._has_unsaved_changes or bool(self._drafts)

    def clear_all_state(self):
        self._drafts.clear()
        self._current_token = None
        self._has_unsaved_changes = False
        self._original_value = ""
        self._original_type = "text"
        self._editing_new = False
        self._renaming_token = None
        self._set_editor_state("text", "")
        self.reference_label.setText("Reference: {mp:<name>}")
        self.refresh_list()

    def _delete_token(self, name: str):
        tokens = library.load_custom_tokens()
        token = tokens.get(name)
        if token is None:
            return
        library.delete_custom_token(name)
        self._drafts.pop(name, None)
        if name == self._current_token:
            self._current_token = None
            self._has_unsaved_changes = False
            self._original_value = ""
            self._original_type = "text"
            self._set_editor_state("text", "")
            self.reference_label.setText("Reference: {mp:<name>}")
        self.refresh_list()
        self.tokens_changed.emit()
        self.token_action.emit("delete", name, token, None)

    def select_first_token(self):
        for i in range(self.token_list.count()):
            item = self.token_list.item(i)
            widget = self.token_list.itemWidget(item)
            if isinstance(widget, TemplateListItem) and not widget._editable:
                self.token_list.setCurrentItem(item)
                return


class SegmentedControl(QFrame):
    """Segmented control for switching bottom panels."""

    index_changed = pyqtSignal(int)

    def __init__(self, labels: list, parent=None):
        super().__init__(parent)
        self.setObjectName("segmentedControl")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.setSpacing(8)

        self.buttons = []
        for i, label in enumerate(labels):
            btn = QPushButton(label)
            btn.setProperty("class", "segmentButton")
            btn.setCheckable(True)
            btn.setAutoDefault(False)
            btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda checked, idx=i: self._on_button_clicked(idx))
            layout.addWidget(btn)
            self.buttons.append(btn)

        layout.addStretch(1)

        if self.buttons:
            self.buttons[0].setChecked(True)

    def _on_button_clicked(self, index: int):
        for i, btn in enumerate(self.buttons):
            btn.setChecked(i == index)
        self.index_changed.emit(index)
