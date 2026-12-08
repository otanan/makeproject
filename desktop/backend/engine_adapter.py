"""Qt-free snapshot rendering shared by previews and project generation.

All library reads by the existing engine are redirected to a disposable root.
Durable library storage is handled by service.py, never by this adapter.
"""

import base64
import contextlib
from assets import descriptor, worker_store
from dataclasses import asdict
import io
import mimetypes
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
import time
import unicodedata

_private_directory = tempfile.TemporaryDirectory(prefix="makeproject-prototype-worker-")
os.environ["MAKEPROJECT_DATA_DIR"] = _private_directory.name
sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))

from makeproject import library
from makeproject.preview import PreviewBuilder, PreviewRequest
from makeproject.template_engine import (
    FileNode, YAMLParseError, _file_template_node, build_file_tree, build_token_context,
    parse_template_metadata_with_error, parse_yaml,
)

# The Lab accepts both YAML extensions on disk. The original loader accepts
# extensionless names and .yaml; adapt explicit .yml includes without changing
# the vendored engine or its reference semantics.
_load_project_template = library.load_project_template

def _load_project_template_with_yml(name):
    if isinstance(name, str) and name.lower().endswith((".yaml", ".yml")):
        name = name[:-5] if name.lower().endswith(".yaml") else name[:-4]
    return _load_project_template(name)

library.load_project_template = _load_project_template_with_yml

library.ensure_directories()
_builder = PreviewBuilder()
_snapshot = {"files": {}, "projects": {}, "settings": None}
_asset_files = {}
_asset_store = None


class AssetContent:
    def __init__(self, value):
        self.value = descriptor(value)


_original_file_template_node = _file_template_node


def _file_template_node(template_name, name, context, *args, **kwargs):
    key = unicodedata.normalize("NFC", template_name).casefold()
    value = _asset_files.get(key)
    if value is not None:
        return FileNode(name, content=AssetContent(value), source_template=template_name, is_binary=True)
    return _original_file_template_node(template_name, name, context, *args, **kwargs)


# The core recursively calls its module helper for whole-folder templates.
import makeproject.template_engine as _template_engine
_template_engine._file_template_node = _file_template_node


def validate_path(name):
    if not isinstance(name, str):
        raise ValueError("Template paths must be text.")
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or any(part in ("", ".", "..") for part in name.split("/"))
            or any(char in name for char in ("\\", ":", "\0", "\r", "\n"))):
        raise ValueError(f"Invalid prototype file path: {name!r}")
    return path


def validate_workspace(workspace):
    if not isinstance(workspace, dict):
        raise ValueError("Workspace must be an object.")
    normalized = {"projects": {}, "files": {}, "binaryFiles": {}, "folders": [], "projectFolders": []}
    for category in ("projects", "files", "binaryFiles"):
        entries = workspace.get(category, {})
        if not isinstance(entries, dict) or len(entries) > 10000:
            raise ValueError("A library may contain at most 10,000 templates per category.")
        for name, value in entries.items():
            validate_path(name)
            if category == "binaryFiles" and isinstance(value, dict):
                value = descriptor(value)
            elif not isinstance(value, str):
                raise ValueError("Template contents must be text or binary assets.")
            if category == "projects" and not name.endswith((".yaml", ".yml")):
                raise ValueError("Project templates need a .yaml or .yml extension.")
            if category == "binaryFiles" and isinstance(value, str):
                base64.b64decode(value, validate=True)
            normalized[category][name] = value
    if normalized["files"].keys() & normalized["binaryFiles"].keys():
        raise ValueError("A template cannot be both text and binary.")
    for category in ("folders", "projectFolders"):
        entries = workspace.get(category, [])
        if not isinstance(entries, list) or len(entries) > 10000:
            raise ValueError("Folder names must be a list of at most 10,000 paths.")
        for name in entries:
            validate_path(name)
        normalized[category] = sorted(set(entries))
    for files, folders in (
        (set(normalized["projects"]), normalized["projectFolders"]),
        (set(normalized["files"]) | set(normalized["binaryFiles"]), normalized["folders"]),
    ):
        all_paths = files | set(folders)
        for path in tuple(all_paths):
            all_paths.update(str(parent) for parent in PurePosixPath(path).parents if str(parent) != ".")
        folded = {}
        for path in all_paths:
            key = unicodedata.normalize("NFC", path).casefold()
            if key in folded and folded[key] != path:
                raise ValueError(f"Names differ only by case: {folded[key]!r} and {path!r}.")
            folded[key] = path
        for path in all_paths:
            if path in files and (path in folders or any(other.startswith(path + "/") for other in all_paths)):
                raise ValueError(f"A file occupies the folder path {path!r}.")
    return normalized


def validate_settings(settings):
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        raise ValueError("Python settings must be an object.")
    result = {"python_preamble": "", "python_interpreter": "", "custom_tokens": {}}
    for key in ("python_preamble", "python_interpreter"):
        value = settings.get(key, "")
        if not isinstance(value, str) or "\0" in value:
            raise ValueError(f"Invalid {key} setting.")
        result[key] = value
    tokens = settings.get("custom_tokens", {})
    if not isinstance(tokens, dict):
        raise ValueError("Custom tokens must be an object.")
    for name, token in tokens.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Custom token names cannot be empty.")
        if isinstance(token, str):
            result["custom_tokens"][name] = token
        elif isinstance(token, dict) and isinstance(token.get("value"), str) and token.get("type") in ("text", "python"):
            result["custom_tokens"][name] = {"type": token["type"], "value": token["value"]}
        else:
            raise ValueError(f"Invalid custom token: {name}.")
    return result


def _sync(request):
    global _asset_files, _asset_store
    workspace = validate_workspace({
        "files": request.get("files", {}), "projects": request.get("projects", {}),
        "binaryFiles": request.get("binaryFiles", {}),
        "folders": request.get("folders", []), "projectFolders": request.get("projectFolders", []),
    })
    files = dict(workspace["files"])
    _asset_files = {unicodedata.normalize("NFC", name).casefold(): value
                    for name, value in workspace["binaryFiles"].items() if isinstance(value, dict)}
    if _asset_files:
        # Reuse integrity/stat caches within a renderer, but recheck routing each request.
        candidate = worker_store(request)
        if _asset_store is None or candidate.root != _asset_store.root:
            _asset_store = candidate
        for value in _asset_files.values():
            _asset_store.resolve(value)
    files.update({name: value if isinstance(value, dict) else base64.b64decode(value)
                  for name, value in workspace["binaryFiles"].items()})
    # Core references use names without .yaml. Normalize .yml names for its loader.
    projects = {name[:-5] if name.endswith(".yaml") else name[:-4]: value for name, value in workspace["projects"].items()}
    # Remove obsolete files and empty directories before writing new files. This
    # permits a previous folder "a/" to become a file "a" (and vice versa).
    for root, names, explicit in (
        (library.get_file_templates_dir(), files, workspace["folders"]),
        (library.get_project_templates_dir(), {name + ".yaml": value for name, value in projects.items()}, workspace["projectFolders"]),
    ):
        desired = set(explicit)
        for name in tuple(names) + tuple(explicit):
            desired.update(str(parent) for parent in PurePosixPath(name).parents if str(parent) != ".")
        for current, directories, existing_files in os.walk(root, topdown=False):
            for filename in existing_files:
                path = Path(current) / filename
                if path.relative_to(root).as_posix() not in names:
                    path.unlink()
            for directory in directories:
                path = Path(current) / directory
                if path.relative_to(root).as_posix() not in desired:
                    path.rmdir()
        for name in desired:
            (root / name).mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        if _snapshot["files"].get(name) != content or not (library.get_file_templates_dir() / name).exists():
            if isinstance(content, dict):
                _asset_store.materialize_snapshot(content, library.get_file_templates_dir() / name)
            else:
                library.save_file_template(name, content)
    for name, content in projects.items():
        if _snapshot["projects"].get(name) != content or not (library.get_project_templates_dir() / (name + ".yaml")).exists():
            library.save_project_template(name, content)
    library._invalidate_template_cache()
    settings = validate_settings(request.get("settings"))
    if settings != _snapshot["settings"]:
        library.save_preferences({
            "python_preamble": settings["python_preamble"],
            "python_interpreter_path": settings["python_interpreter"] or str(sys.executable),
        })
        library.save_custom_tokens(settings["custom_tokens"])
    _snapshot.update(files=files, projects=projects, settings=settings)


def serialize_node(node, parent=""):
    path = f"{parent}/{node.name}" if parent else node.name
    result = {"name": node.name, "path": path, "kind": "folder" if node.is_folder else "file"}
    if node.source_template:
        result["sourceTemplate"] = node.source_template
    if node.is_folder:
        result["children"] = [serialize_node(child, path) for child in node.children]
    elif isinstance(node.content, AssetContent):
        result["asset"] = node.content.value
    elif isinstance(node.content, bytes):
        mime = mimetypes.guess_type(node.name)[0] or "application/octet-stream"
        result["dataUrl"] = f"data:{mime};base64,{base64.b64encode(node.content).decode('ascii')}"
    else:
        result["content"] = node.content
    return result


def error_record(error):
    result = {"message": str(error)}
    for attribute in ("code", "line", "template_name", "template_line", "template_kind"):
        value = getattr(error, attribute, None)
        if value is not None:
            result[attribute] = value
    return result


def standalone_file_tree(request, context):
    """Render one library source with the chosen output filename as its context.

    A library file need not be included by the open project. Reuse the engine's
    file renderer directly, preserving binary handling and source diagnostics,
    without interpreting the selected output name as YAML or template syntax.
    """
    selection = request.get("fileTemplate")
    if not isinstance(selection, dict):
        raise ValueError("Choose a file template and an output filename.")
    path, name = selection.get("path"), selection.get("outputName")
    validate_path(path)
    validate_path(name)
    if "/" in name:
        raise ValueError("The output filename must be a name, not a folder path.")
    if path not in request.get("files", {}) and path not in request.get("binaryFiles", {}):
        raise ValueError("That file template is unavailable. Select a saved file or an open draft.")
    if path in request.get("binaryFiles", {}):
        # Explicit binary snapshots must stay binary even when their bytes are
        # valid UTF-8 and their extension is unknown to the legacy engine.
        value = request["binaryFiles"][path]
        child = FileNode(name, content=AssetContent(value) if isinstance(value, dict) else base64.b64decode(value, validate=True),
                         source_template=path, is_binary=True)
    else:
        child = _file_template_node(path, name, context, path, allow_missing_templates=False)
    return FileNode("", is_folder=True, children=[child])


def preview(request, *, strict=False):
    started = time.perf_counter()
    result = {"revision": request.get("revision", 0), "tree": [], "elapsed_ms": 0, "fields": [], "description": ""}
    try:
        yaml_text = request.get("yaml", "")
        if not isinstance(yaml_text, str):
            raise ValueError("Project YAML must be text.")
        metadata, error, line = parse_template_metadata_with_error(yaml_text)
        if metadata:
            result["fields"] = [asdict(field) for field in metadata.fields]
            result["description"] = metadata.description or ""
        if error:
            raise YAMLParseError(error, line=line)
        _sync(request)
        supplied = request.get("tokens", {})
        if not isinstance(supplied, dict):
            raise ValueError("Details must be an object.")
        tokens = {field.token: field.default for field in metadata.fields} if metadata else {}
        tokens.update(supplied)
        # Match DetailsPanel: a cleared field uses its declared default. Keep
        # this in the adapter so preview and both generation paths agree.
        if metadata:
            for field in metadata.fields:
                value = tokens.get(field.token, "")
                if field.default and isinstance(value, str) and not value.strip():
                    tokens[field.token] = field.default
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            if strict and "fileTemplate" in request:
                context = build_token_context(None, request.get("title", ""), "", tokens, resolve_extra_tokens=True)
                root = standalone_file_tree(request, context)
            elif strict:
                data, error = parse_yaml(yaml_text)
                if error:
                    match = re.search(r"line\s+(\d+)", error)
                    raise YAMLParseError(error, line=int(match.group(1)) if match else None)
                context = build_token_context(data, request.get("title", ""), "", tokens, resolve_extra_tokens=True)
                root = build_file_tree(data, context, allow_missing_templates=False)
            else:
                rendered = _builder(PreviewRequest(result["revision"], yaml_text, request.get("title", ""), tokens))
                if rendered.error:
                    if getattr(rendered.error, "line", None) is None:
                        match = re.search(r"line\s+(\d+)", str(rendered.error))
                        if match:
                            rendered.error.line = int(match.group(1))
                    raise rendered.error
                if rendered.warning:
                    result["warning"] = {"message": rendered.warning, "line": rendered.warning_line}
                root = rendered.tree
        result["tree"] = [serialize_node(child) for child in root.children] if root else []
    except Exception as error:
        result["error"] = error_record(error)
    result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return result
