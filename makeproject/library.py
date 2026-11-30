"""
Persistence layer for MakeProject.
Handles storage in ~/Library/Application Support/MakeProject/
"""

import os
import sys
import tempfile
import stat
import threading
from copy import deepcopy
import yaml
from pathlib import Path
from typing import Dict, List, Optional, Union

from .constants import FontSizes, FileSystem, Defaults, CacheLimits

# Application Support paths
APP_SUPPORT_DIR = (
    Path(os.environ["MAKEPROJECT_DATA_DIR"]).expanduser()
    if os.environ.get("MAKEPROJECT_DATA_DIR")
    else Path.home() / "Library" / "Application Support" / "MakeProject"
)
DEFAULT_PROJECT_TEMPLATES_DIR = APP_SUPPORT_DIR / "project_templates"
DEFAULT_FILE_TEMPLATES_DIR = APP_SUPPORT_DIR / "file_templates"
FILE_TEMPLATES_PATH = APP_SUPPORT_DIR / "file_templates.yaml"
CUSTOM_TOKENS_PATH = APP_SUPPORT_DIR / "custom_tokens.yaml"
PREFERENCES_PATH = APP_SUPPORT_DIR / "preferences.yaml"
UPDATES_DIR = APP_SUPPORT_DIR / "updates"
APP_OPENED_PREF_KEY = "app_opened"
CUSTOM_TOKENS_PREF_KEY = "custom_tokens_path"
PROJECT_GENERATION_DIR_PREF_KEY = "project_generation_dir"
PYTHON_INTERPRETER_PREF_KEY = "python_interpreter_path"
PYTHON_PREAMBLE_PREF_KEY = "python_preamble"
UI_FONT_SIZE_PREF_KEY = "ui_font_size"
EDITOR_FONT_SIZE_PREF_KEY = "editor_font_size"
DEFAULT_PYTHON_INTERPRETER = Path(sys.executable)
DEFAULT_PROJECT_GENERATION_DIR = Path.home()
DEFAULT_UI_FONT_SIZE = FontSizes.DEFAULT_UI
DEFAULT_EDITOR_FONT_SIZE = FontSizes.DEFAULT_EDITOR
IGNORED_TEMPLATE_DIRS = FileSystem.IGNORED_VCS_DIRS
IGNORED_TEMPLATE_FILES = FileSystem.IGNORED_OS_FILES

# Preference caching - reduces YAML parsing overhead
_preferences_cache = None
_preferences_mtime = None

# Shared directory inventories avoid repeated recursive file-stat scans.
_inventory_cache = {}

# Template content caching - reduces disk I/O on repeated loads (LRU cache)
from collections import OrderedDict
_content_cache_lock = threading.RLock()
_template_content_cache = OrderedDict()  # name -> content
_template_content_mtimes = {}  # name -> mtime (for external change detection)
_template_content_max_size = CacheLimits.TEMPLATE_CONTENT_CACHE

# Default file templates seeded on first run (use actual file extensions)
DEFAULT_FILE_TEMPLATES = {
    "main.py": '''#!/usr/bin/env python3
"""
{mp:title} - {mp:description}
"""

def main():
    print("Hello from {mp:title}!")

if __name__ == "__main__":
    main()
''',
    "preamble.sty": r'''\NeedsTeXFormat{LaTeX2e}
\ProvidesPackage{preamble}[{mp:title} Package]

% Common packages
\RequirePackage{amsmath}
\RequirePackage{amssymb}
\RequirePackage{graphicx}

% Custom commands
\newcommand{\project}{{mp:title}}

\endinput
'''
}

# Default custom tokens seeded on first run
DEFAULT_CUSTOM_TOKENS = {
    "email": "myemail@gmail.com"
}


def _ensure_app_support_dir():
    """Create base app support directories."""
    APP_SUPPORT_DIR.mkdir(parents=True, exist_ok=True)
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)


def ensure_directories():
    """Create required directories if they don't exist."""
    _ensure_app_support_dir()
    get_project_templates_dir().mkdir(parents=True, exist_ok=True)
    get_file_templates_dir().mkdir(parents=True, exist_ok=True)


def _has_app_opened() -> bool:
    """Return True if the app appears to have been opened before."""
    if PREFERENCES_PATH.exists():
        return True
    if CUSTOM_TOKENS_PATH.exists():
        return True
    if FILE_TEMPLATES_PATH.exists():
        return True
    project_dir = get_project_templates_dir()
    if project_dir.exists() and any(project_dir.glob("*.yaml")):
        return True
    return False


def _mark_app_opened():
    """Persist the app-opened flag for future launches."""
    prefs = load_preferences()
    if prefs.get(APP_OPENED_PREF_KEY) is True:
        return
    prefs[APP_OPENED_PREF_KEY] = True
    save_preferences(prefs)


def seed_defaults():
    """Seed default file templates on first app launch."""
    ensure_directories()
    _migrate_file_templates()
    if not _has_file_templates() and not _has_app_opened():
        save_file_templates(DEFAULT_FILE_TEMPLATES)


def seed_custom_tokens():
    """Seed default custom tokens on first run, ensure required defaults exist."""
    ensure_directories()
    tokens_path = get_custom_tokens_path()
    if not tokens_path.exists():
        save_custom_tokens(DEFAULT_CUSTOM_TOKENS)
        return


def initialize():
    """Initialize the library on app startup."""
    ensure_directories()
    seed_defaults()
    seed_custom_tokens()
    _mark_app_opened()


def get_project_templates_dir() -> Path:
    """Return the project templates directory, honoring user preferences."""
    return _get_path_preference("project_templates_dir", DEFAULT_PROJECT_TEMPLATES_DIR)


def get_file_templates_dir() -> Path:
    """Return the file templates directory, honoring user preferences."""
    return _get_path_preference("file_templates_dir", DEFAULT_FILE_TEMPLATES_DIR)


def get_custom_tokens_path() -> Path:
    """Return the custom tokens file path, honoring user preferences."""
    return _get_path_preference(CUSTOM_TOKENS_PREF_KEY, CUSTOM_TOKENS_PATH)


def set_custom_tokens_path(custom_tokens_path: Path):
    """Persist the custom tokens storage location."""
    prefs = load_preferences()
    prefs[CUSTOM_TOKENS_PREF_KEY] = str(custom_tokens_path)
    save_preferences(prefs)


def set_template_paths(project_templates_dir: Path, file_templates_dir: Path):
    """Persist template storage locations."""
    prefs = load_preferences()
    prefs["project_templates_dir"] = str(project_templates_dir)
    prefs["file_templates_dir"] = str(file_templates_dir)
    save_preferences(prefs)


def get_project_generation_dir() -> Path:
    """Return the default start directory for project generation."""
    prefs = load_preferences()
    path_value = prefs.get(PROJECT_GENERATION_DIR_PREF_KEY)
    if isinstance(path_value, str) and path_value.strip():
        path = Path(path_value).expanduser()
        if path.exists() and path.is_dir():
            return path
    return DEFAULT_PROJECT_GENERATION_DIR


def set_project_generation_dir(project_generation_dir: Optional[Path]):
    """Persist the default start directory for project generation."""
    _set_path_preference(PROJECT_GENERATION_DIR_PREF_KEY, project_generation_dir)


def get_python_interpreter_path() -> Path:
    """Return the Python interpreter path, honoring user preferences."""
    return _get_path_preference(PYTHON_INTERPRETER_PREF_KEY, DEFAULT_PYTHON_INTERPRETER)


def set_python_interpreter_path(python_interpreter_path: Optional[Path]):
    """Persist the Python interpreter path preference."""
    _set_path_preference(PYTHON_INTERPRETER_PREF_KEY, python_interpreter_path)


def get_python_preamble() -> str:
    """Return the Python preamble code, honoring user preferences."""
    prefs = load_preferences()
    value = prefs.get(PYTHON_PREAMBLE_PREF_KEY)
    return value if isinstance(value, str) else ""


def set_python_preamble(preamble: str):
    """Persist the Python preamble code."""
    prefs = load_preferences()
    prefs[PYTHON_PREAMBLE_PREF_KEY] = preamble if isinstance(preamble, str) else ""
    save_preferences(prefs)


def get_ui_font_size() -> int:
    """Return the UI font size."""
    return _get_int_preference(UI_FONT_SIZE_PREF_KEY, DEFAULT_UI_FONT_SIZE, FontSizes.MIN, FontSizes.MAX)


def set_ui_font_size(size: int):
    """Persist the UI font size preference."""
    _set_int_preference(UI_FONT_SIZE_PREF_KEY, size, DEFAULT_UI_FONT_SIZE, FontSizes.MIN, FontSizes.MAX)


def get_editor_font_size() -> int:
    """Return the editor font size for code editors."""
    return _get_int_preference(EDITOR_FONT_SIZE_PREF_KEY, DEFAULT_EDITOR_FONT_SIZE, FontSizes.MIN, FontSizes.MAX)


def set_editor_font_size(size: int):
    """Persist the editor font size preference."""
    _set_int_preference(EDITOR_FONT_SIZE_PREF_KEY, size, DEFAULT_EDITOR_FONT_SIZE, FontSizes.MIN, FontSizes.MAX)


# --- Project Templates ---

def _sanitize_project_template_name(name: str) -> Optional[Path]:
    """Sanitize a project template name that may include folder paths."""
    try:
        # Remove .yaml extension if present
        if name.endswith(".yaml"):
            name = name[:-5]
        path = Path(name.strip().replace("\\", "/"))
    except Exception:
        return None
    if not path.name:
        return None
    if path.is_absolute():
        return None
    if ".." in path.parts:
        return None
    return path


def _project_template_path_from_name(name: str) -> Optional[Path]:
    """Get the full path for a project template name (which may include folders)."""
    path = _sanitize_project_template_name(name)
    if not path:
        return None
    return _contained_path(get_project_templates_dir(), f"{path}.yaml")


def _inventory(base_dir: Path, *, projects: bool = False):
    """Cache one inventory; only directory metadata can invalidate file names.

    Directory mtimes change on additions/removals/renames, including in nested
    folders. Content edits do not change this inventory and are checked on load.
    """
    key = (str(base_dir.resolve()), projects)
    cached = _inventory_cache.get(key)
    if cached is not None:
        fingerprints, names, folders = cached
        try:
            if all(path.stat().st_mtime_ns == stamp for path, stamp in fingerprints):
                return names.copy(), folders.copy()
        except OSError:
            pass
    names, folders, fingerprints = [], set(), []
    if not base_dir.is_dir():
        return [], []
    for directory, children, filenames in os.walk(base_dir):
        directory = Path(directory)
        children[:] = [name for name in children
                       if name not in IGNORED_TEMPLATE_DIRS
                       and not (directory / name).is_symlink()]
        try:
            fingerprints.append((directory, directory.stat().st_mtime_ns))
        except OSError:
            continue
        if directory == base_dir:
            folders.update(name for name in children if not name.startswith("."))
        for filename in filenames:
            if filename in IGNORED_TEMPLATE_FILES or filename.startswith("._"):
                continue
            if projects and not filename.endswith(".yaml"):
                continue
            path = directory / filename
            if not path.is_file():
                continue
            rel = path.relative_to(base_dir)
            names.append((rel.with_suffix("") if projects else rel).as_posix())
            if len(rel.parts) > 1:
                folders.add(rel.parts[0])
    names.sort(key=str.casefold)
    folders = sorted(folders, key=str.casefold)
    _inventory_cache[key] = (fingerprints, names, folders)
    return names.copy(), folders.copy()


def _invalidate_template_cache():
    """Invalidate inventories after an in-app filesystem mutation."""
    _inventory_cache.clear()


def _iter_project_template_files() -> List[Path]:
    base_dir = get_project_templates_dir()
    names, _ = _inventory(base_dir, projects=True)
    return [base_dir / f"{name}.yaml" for name in names]


def list_project_templates() -> List[str]:
    ensure_directories()
    return _inventory(get_project_templates_dir(), projects=True)[0]


def list_project_template_folders() -> List[str]:
    ensure_directories()
    return _inventory(get_project_templates_dir(), projects=True)[1]


def get_project_templates_in_folder(folder: str) -> List[str]:
    """List templates inside a specific folder (sorted alphabetically)."""
    ensure_directories()
    base_dir = get_project_templates_dir()
    folder_path = _contained_path(base_dir, folder)
    if folder_path is None or not folder_path.is_dir():
        return []
    templates = []
    for f in folder_path.rglob("*.yaml"):
        if f.is_file():
            rel = f.relative_to(base_dir)
            if any(part in IGNORED_TEMPLATE_DIRS for part in rel.parts[:-1]):
                continue
            if rel.name in IGNORED_TEMPLATE_FILES or rel.name.startswith("._"):
                continue
            name = rel.with_suffix("").as_posix()
            templates.append(name)
    templates.sort(key=lambda x: x.lower())
    return templates


def _file_signature(path: Path):
    info = path.stat()
    return (str(path.absolute()), info.st_mtime_ns, info.st_size, info.st_ino)


def _cache_template_content(name: str, content: str, mtime):
    """Add a verified snapshot to the shared LRU cache."""
    with _content_cache_lock:
        _template_content_cache[name] = content
        _template_content_mtimes[name] = mtime
        _template_content_cache.move_to_end(name)
        while len(_template_content_cache) > _template_content_max_size:
            oldest_name, _ = _template_content_cache.popitem(last=False)
            _template_content_mtimes.pop(oldest_name, None)


def load_project_template(name: str) -> Optional[str]:
    """Load a consistent cache snapshot, including while preview reads in a worker."""
    path = _project_template_path_from_name(name)
    if path is None:
        return None
    try:
        signature = _file_signature(path)
        with _content_cache_lock:
            if (name in _template_content_cache
                    and _template_content_mtimes.get(name) == signature):
                _template_content_cache.move_to_end(name)
                return _template_content_cache[name]
        content = path.read_text(encoding="utf-8")
        # A UI save may replace the file while the worker is reading it. Never
        # cache the earlier content under the newer file's signature.
        if signature == _file_signature(path):
            _cache_template_content(name, content, signature)
        return content
    except (OSError, UnicodeError):
        with _content_cache_lock:
            _template_content_cache.pop(name, None)
            _template_content_mtimes.pop(name, None)
        return None


def get_project_template_path(name: str) -> Path:
    """Get a project template path by name (supports folder paths)."""
    path = _project_template_path_from_name(name)
    if path:
        return path
    raise ValueError("Invalid project template name")


def save_project_template(name: str, content: str):
    """Save a project template with the given name (supports folder paths)."""
    ensure_directories()
    path = _project_template_path_from_name(name)
    if not path:
        raise ValueError("Invalid project template name")
    _atomic_write(path, content)

    # Update content cache with saved content
    try:
        mtime = _file_signature(path)
        _cache_template_content(name, content, mtime)
    except Exception:
        pass

    _invalidate_template_cache()


def delete_project_template(name: str) -> bool:
    """Delete a project template by name (supports folder paths). Returns True if deleted."""
    global _template_content_cache, _template_content_mtimes

    path = _project_template_path_from_name(name)
    if path and path.exists():
        path.unlink()
        # Clean up empty parent folders
        _cleanup_empty_project_folders(path.parent)

        # Remove from content cache
        with _content_cache_lock:
            _template_content_cache.pop(name, None)
            _template_content_mtimes.pop(name, None)

        _invalidate_template_cache()
        return True
    return False


def _cleanup_empty_project_folders(folder: Path):
    """No longer automatically removes empty folders - folders persist until explicitly deleted."""
    pass


def rename_project_template(old_name: str, new_name: str) -> bool:
    """Rename without overwriting a different template."""
    return _rename_path(_project_template_path_from_name(old_name),
                        _project_template_path_from_name(new_name))


def move_project_template_to_folder(name: str, folder: str) -> str | None:
    basename = _sanitize_project_template_name(name)
    if basename is None or _sanitize_template_name(folder) is None:
        return None
    new_name = f"{folder}/{basename.name}"
    return new_name if rename_project_template(name, new_name) else None


def move_project_template_out_of_folder(name: str) -> str | None:
    basename = _sanitize_project_template_name(name)
    if basename is None:
        return None
    return basename.name if rename_project_template(name, basename.name) else None


def create_project_template_folder(folder: str) -> bool:
    """Create an empty project template folder. Returns True if created."""
    ensure_directories()
    path = _sanitize_project_template_name(folder)
    if not path:
        return False
    folder_path = _contained_path(get_project_templates_dir(), folder)
    if folder_path is None or folder_path.exists():
        return False
    folder_path.mkdir(parents=True, exist_ok=True)
    _invalidate_template_cache()
    return True


def rename_project_template_folder(old_name: str, new_name: str) -> bool:
    """Rename a project template folder. Returns True if renamed."""
    base_dir = get_project_templates_dir()
    old_path = _contained_path(base_dir, old_name)
    new_path = _contained_path(base_dir, new_name)
    if old_path is None or not old_path.is_dir():
        return False
    return _rename_path(old_path, new_path)


def delete_project_template_folder(folder: str) -> bool:
    """Delete a project template folder and all its contents. Returns True if deleted."""
    base_dir = get_project_templates_dir()
    folder_path = _contained_path(base_dir, folder)
    if folder_path is None or not folder_path.is_dir():
        return False
    import shutil
    shutil.rmtree(folder_path)
    _invalidate_template_cache()
    return True


# --- File Templates ---

def _sanitize_template_name(name: str) -> Optional[Path]:
    try:
        path = Path(name.strip().replace("\\", "/"))
    except Exception:
        return None
    if not path.name:
        return None
    if path.is_absolute():
        return None
    if ".." in path.parts:
        return None
    return path


def _contained_path(base_dir: Path, name: str) -> Optional[Path]:
    relative = _sanitize_template_name(name)
    if relative is None:
        return None
    path = base_dir / relative
    try:
        path.resolve().relative_to(base_dir.resolve())
    except (ValueError, OSError, RuntimeError):
        return None
    return path


def _template_path_from_name(name: str) -> Optional[Path]:
    return _contained_path(get_file_templates_dir(), name)


def _iter_template_files() -> List[Path]:
    base_dir = get_file_templates_dir()
    names, _ = _inventory(base_dir)
    return [base_dir / name for name in names]


def _has_file_templates() -> bool:
    return any(True for _ in _iter_template_files())


def _migrate_file_templates():
    if not FILE_TEMPLATES_PATH.exists():
        return
    if _has_file_templates():
        return
    try:
        with open(FILE_TEMPLATES_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except Exception:
        return
    templates: Dict[str, str] = {}
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and "name" in item:
                templates[item["name"]] = item.get("content", "")
    elif isinstance(data, dict):
        templates = data
    if not templates:
        return
    save_file_templates(templates)
    try:
        backup_path = FILE_TEMPLATES_PATH.with_suffix(".yaml.bak")
        if backup_path.exists():
            backup_path.unlink()
        FILE_TEMPLATES_PATH.rename(backup_path)
    except OSError:
        pass

def load_file_templates() -> Dict[str, str]:
    """Load all file templates from disk, preserving order."""
    ensure_directories()
    templates = {}
    for path in _iter_template_files():
        try:
            rel = path.relative_to(get_file_templates_dir()).as_posix()
            templates[rel] = path.read_text(encoding="utf-8")
        except Exception:
            continue
    return templates


def save_file_templates(templates: Dict[str, str]):
    """Replace the collection, writing new files before removing obsolete ones."""
    ensure_directories()
    for name, content in templates.items():
        if _template_path_from_name(name) is None or not isinstance(content, (str, bytes)):
            raise ValueError(f"Invalid file template: {name!r}")
    old_names = set(list_file_template_names())
    for name, content in templates.items():
        save_file_template(name, content)
    for name in old_names - set(templates):
        delete_file_template(name)


def list_file_template_names() -> List[str]:
    ensure_directories()
    return _inventory(get_file_templates_dir())[0]


def save_file_templates_list(templates: List[Dict]):
    """Save file templates as ordered list."""
    templates_dict = {}
    for item in templates:
        if isinstance(item, dict) and "name" in item:
            templates_dict[item["name"]] = item.get("content", "")
    save_file_templates(templates_dict)


def get_file_template(name: str) -> Optional[Union[str, bytes]]:
    """Get a single file template by name.

    Returns:
        str for text files, bytes for binary files, or None if not found.
    """
    path = _template_path_from_name(name)
    if not path or not path.exists():
        return None
    try:
        from .template_engine import BINARY_EXTENSIONS
        content = path.read_bytes()
        if path.suffix.lower() in BINARY_EXTENSIONS or b"\0" in content:
            return content
        return content.decode("utf-8")
    except UnicodeDecodeError:
        # If text decode fails, it's a binary file - read as bytes
        try:
            return path.read_bytes()
        except Exception:
            return None
    except Exception:
        return None


def get_file_template_path(name: str) -> Optional[Path]:
    """Get a file template path by name."""
    path = _template_path_from_name(name)
    if not path or not path.exists():
        return None
    return path


def _atomic_write(path: Path, content: Union[str, bytes]):
    """Replace a saved file only after its complete new contents are written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    descriptor, temporary = tempfile.mkstemp(prefix=".makeproject-", dir=path.parent)
    temporary_path = Path(temporary)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content.encode("utf-8") if isinstance(content, str) else content)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            temporary_path.chmod(mode)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def save_file_template(name: str, content: Union[str, bytes]):
    """Save text or binary content without truncating an existing file on failure."""
    ensure_directories()
    path = _template_path_from_name(name)
    if not path:
        raise ValueError("Invalid file template name")
    _atomic_write(path, content)
    _invalidate_template_cache()


def _rename_path(old_path: Optional[Path], new_path: Optional[Path]) -> bool:
    if old_path is None or new_path is None or not old_path.exists():
        return False
    if new_path.exists() and not old_path.samefile(new_path):
        return False
    new_path.parent.mkdir(parents=True, exist_ok=True)
    old_path.rename(new_path)
    _invalidate_template_cache()
    return True


def rename_file_template(old_name: str, new_name: str) -> bool:
    """Rename in place, preserving binary bytes and refusing a name collision."""
    return _rename_path(_template_path_from_name(old_name), _template_path_from_name(new_name))


def delete_file_template(name: str) -> bool:
    path = _template_path_from_name(name)
    if path is None or not path.is_file():
        return False
    try:
        path.unlink()
    except OSError:
        return False
    _invalidate_template_cache()
    return True


def list_file_template_folders() -> List[str]:
    ensure_directories()
    return _inventory(get_file_templates_dir())[1]


def get_file_templates_in_folder(folder: str) -> List[str]:
    """List file templates inside a specific folder (sorted alphabetically)."""
    ensure_directories()
    base_dir = get_file_templates_dir()
    folder_path = _contained_path(base_dir, folder)
    if folder_path is None or not folder_path.is_dir():
        return []
    templates = []
    for f in folder_path.rglob("*"):
        if f.is_file():
            rel = f.relative_to(base_dir)
            if any(part in IGNORED_TEMPLATE_DIRS for part in rel.parts[:-1]):
                continue
            if rel.name in IGNORED_TEMPLATE_FILES or rel.name.startswith("._"):
                continue
            templates.append(rel.as_posix())
    templates.sort(key=lambda x: x.lower())
    return templates


def move_file_template_to_folder(name: str, folder: str) -> str | None:
    """Move a file template into a folder. Returns new name or None on failure."""
    path = _template_path_from_name(name)
    if not path or not path.exists():
        return None
    
    template_basename = Path(name).name
    new_name = f"{folder}/{template_basename}"
    new_path = _template_path_from_name(new_name)
    
    if not new_path:
        return None
    if new_path.exists():
        return None
    
    new_path.parent.mkdir(parents=True, exist_ok=True)
    path.rename(new_path)
    _cleanup_empty_file_folders(path.parent)
    _invalidate_template_cache()
    return new_name


def move_file_template_out_of_folder(name: str) -> str | None:
    """Move a file template out of its folder to the root. Returns new name or None."""
    path = _template_path_from_name(name)
    if not path or not path.exists():
        return None
    
    template_basename = Path(name).name
    base_dir = get_file_templates_dir()
    new_path = base_dir / template_basename
    
    if new_path.exists():
        return None
    
    path.rename(new_path)
    _cleanup_empty_file_folders(path.parent)
    _invalidate_template_cache()
    return template_basename


def _cleanup_empty_file_folders(folder: Path):
    """No longer automatically removes empty folders - folders persist until explicitly deleted."""
    pass


def create_file_template_folder(folder: str) -> bool:
    """Create an empty file template folder. Returns True if created."""
    ensure_directories()
    path = _sanitize_template_name(folder)
    if not path:
        return False
    folder_path = _contained_path(get_file_templates_dir(), folder)
    if folder_path is None or folder_path.exists():
        return False
    folder_path.mkdir(parents=True, exist_ok=True)
    _invalidate_template_cache()
    return True


def rename_file_template_folder(old_name: str, new_name: str) -> bool:
    """Rename a file template folder. Returns True if renamed."""
    base_dir = get_file_templates_dir()
    old_path = _contained_path(base_dir, old_name)
    new_path = _contained_path(base_dir, new_name)
    if old_path is None or not old_path.is_dir():
        return False
    return _rename_path(old_path, new_path)


def delete_file_template_folder(folder: str) -> bool:
    """Delete a file template folder and all its contents. Returns True if deleted."""
    base_dir = get_file_templates_dir()
    folder_path = _contained_path(base_dir, folder)
    if folder_path is None or not folder_path.is_dir():
        return False
    import shutil
    shutil.rmtree(folder_path)
    _invalidate_template_cache()
    return True


# --- Custom Tokens ---

def _normalize_custom_token(value) -> Dict[str, str]:
    if isinstance(value, dict):
        if "type" in value and "value" in value:
            token_type = value.get("type", "text")
            if isinstance(token_type, str):
                token_type = token_type.lower()
            else:
                token_type = "text"
            token_value = value.get("value", "")
            return {
                "type": "python" if token_type == "python" else "text",
                "value": "" if token_value is None else str(token_value),
            }
        if "python" in value:
            token_value = value.get("python", "")
            return {
                "type": "python",
                "value": "" if token_value is None else str(token_value),
            }
    return {"type": "text", "value": "" if value is None else str(value)}


def load_custom_tokens() -> Dict[str, Dict[str, str]]:
    """Load custom tokens from disk."""
    ensure_directories()
    path = get_custom_tokens_path()
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
                if not isinstance(data, dict):
                    return {}
                tokens = {}
                for name, value in data.items():
                    tokens[str(name)] = _normalize_custom_token(value)
                return tokens
        except Exception:
            return {}
    return {}


def save_custom_tokens(tokens: Dict[str, Dict[str, str]]):
    """Save custom tokens to disk."""
    ensure_directories()
    path = get_custom_tokens_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = {}
    for name, token in tokens.items():
        if not isinstance(token, dict):
            serialized[name] = "" if token is None else str(token)
            continue
        token_type = token.get("type", "text")
        if isinstance(token_type, str):
            token_type = token_type.lower()
        else:
            token_type = "text"
        token_value = token.get("value", "")
        if token_type == "python":
            serialized[name] = {
                "type": "python",
                "value": "" if token_value is None else str(token_value),
            }
        else:
            serialized[name] = "" if token_value is None else str(token_value)
    _atomic_write(path, yaml.safe_dump(serialized, default_flow_style=False, allow_unicode=True))


def update_custom_token(name: str, value: str, token_type: str = "text"):
    """Add or update a custom token."""
    tokens = load_custom_tokens()
    token_type = token_type.lower() if isinstance(token_type, str) else "text"
    tokens[name] = {
        "type": "python" if token_type == "python" else "text",
        "value": value,
    }
    save_custom_tokens(tokens)


def delete_custom_token(name: str) -> bool:
    """Delete a custom token by name. Returns True if deleted."""
    tokens = load_custom_tokens()
    if name in tokens:
        del tokens[name]
        save_custom_tokens(tokens)
        return True
    return False


# --- Preferences ---

def load_preferences() -> Dict:
    """Load user preferences from disk with caching."""
    global _preferences_cache, _preferences_mtime
    _ensure_app_support_dir()

    if PREFERENCES_PATH.exists():
        try:
            # Check if cache is valid by comparing modification time
            current_mtime = _file_signature(PREFERENCES_PATH)
            if _preferences_cache is not None and _preferences_mtime == current_mtime:
                return deepcopy(_preferences_cache)

            # Cache miss or invalidated - load from disk
            with open(PREFERENCES_PATH, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
                _preferences_cache = data if isinstance(data, dict) else {}
                _preferences_mtime = current_mtime
                return deepcopy(_preferences_cache)
        except Exception:
            return {}
    return {}


def save_preferences(prefs: Dict):
    """Save user preferences to disk and update cache."""
    global _preferences_cache, _preferences_mtime
    _ensure_app_support_dir()
    _atomic_write(PREFERENCES_PATH, yaml.safe_dump(prefs, default_flow_style=False, allow_unicode=True))

    # Update cache with the saved data
    _preferences_cache = deepcopy(prefs)
    _preferences_mtime = _file_signature(PREFERENCES_PATH) if PREFERENCES_PATH.exists() else None


# Preference helper functions - reduce duplication in get/set methods
def _get_path_preference(key: str, default: Path) -> Path:
    """Generic path preference getter with validation and expansion."""
    prefs = load_preferences()
    path_value = prefs.get(key)
    if isinstance(path_value, str) and path_value.strip():
        return Path(path_value).expanduser()
    return default


def _set_path_preference(key: str, value: Optional[Path]):
    """Generic path preference setter with None handling."""
    prefs = load_preferences()
    if value is None:
        prefs.pop(key, None)
    else:
        path_value = str(value).strip()
        if path_value:
            prefs[key] = path_value
        else:
            prefs.pop(key, None)
    save_preferences(prefs)


def _get_int_preference(key: str, default: int, min_val: int, max_val: int) -> int:
    """Generic integer preference getter with range validation."""
    prefs = load_preferences()
    value = prefs.get(key, default)
    if isinstance(value, int) and min_val <= value <= max_val:
        return value
    return default


def _set_int_preference(key: str, value: int, default: int, min_val: int, max_val: int):
    """Generic integer preference setter with range validation."""
    prefs = load_preferences()
    if isinstance(value, int) and min_val <= value <= max_val:
        prefs[key] = value
    else:
        prefs[key] = default
    save_preferences(prefs)


def get_preference(key: str, default=None):
    """Get a single preference value."""
    prefs = load_preferences()
    return prefs.get(key, default)


def set_preference(key: str, value):
    """Set a single preference value."""
    prefs = load_preferences()
    prefs[key] = value
    save_preferences(prefs)
