"""Pure library transformations and bounded, read-only Finder imports.

Saved templates and their unsaved editor drafts are intentionally separate inputs.
A rename changes both sets of references, without silently saving other edits.
"""

import base64
import codecs
from assets import BINARY_EXTENSIONS, descriptor
from copy import deepcopy
import os
from pathlib import Path, PurePosixPath
import stat
import unicodedata

from engine_adapter import validate_path, validate_settings, validate_workspace
from makeproject.refactoring import ReferenceRewriteError
from reference_updates import rewrite_references

MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_ENTRIES = 10000


class ManagementError(ValueError):
    def __init__(self, message, code="INVALID_REQUEST"):
        super().__init__(message)
        self.code = code


def canonical(workspace):
    """Include implicit parent folders so moving the last file preserves them."""
    result = validate_workspace(workspace)
    # Match read_workspace's byte/extension classification, including when an
    # ASCII PDF becomes a .txt file (or a text template gets a binary suffix).
    text_files, binary_files = result["files"], result["binaryFiles"]
    result["files"], result["binaryFiles"] = {}, {}
    for path, text in text_files.items():
        _insert_file(result, "files", path, text.encode("utf-8"))
    for path, data in binary_files.items():
        if isinstance(data, dict):
            result["binaryFiles"][path] = descriptor(data)
        else:
            _insert_file(result, "files", path, base64.b64decode(data, validate=True))
    for collection, folder_key in (("projects", "projectFolders"), ("files", "folders")):
        folders = set(result[folder_key])
        paths = set(result[collection]) | folders
        if collection == "files":
            paths.update(result["binaryFiles"])
        for path in paths:
            folders.update(str(parent) for parent in PurePosixPath(path).parents if str(parent) != ".")
        result[folder_key] = sorted(folders)
    # The engine's project loader removes YAML extensions; two extensions for
    # the same name would otherwise silently shadow each other in previews.
    stems = set()
    for path in result["projects"]:
        stem = folded(str(PurePosixPath(path).with_suffix("")))
        if stem in stems:
            raise ManagementError(f"Project templates share the same name: {path}.", "COLLISION")
        stems.add(stem)
    return result


def folder_key(collection):
    return "projectFolders" if collection == "projects" else "folders"


def entries(workspace, collection):
    result = {path: "file" for path in workspace[collection]}
    if collection == "files":
        result.update({path: "file" for path in workspace["binaryFiles"]})
    result.update({path: "folder" for path in workspace[folder_key(collection)]})
    return result


def folded(path):
    return unicodedata.normalize("NFC", path).casefold()


def within(path, parent):
    return path == parent or path.startswith(parent + "/")


def remap(path, old, new):
    return new + path[len(old):] if within(path, old) else path


def checked_path(value, *, root=False):
    if root and value == "":
        return ""
    validate_path(value)
    if any(part != part.strip() or not part.strip() for part in value.split("/")):
        raise ManagementError("Names cannot start or end with whitespace.")
    if any(part in {".DS_Store", "Thumbs.db"} for part in value.split("/")):
        raise ManagementError("System metadata files cannot be used as template names.")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ManagementError("Names cannot contain control characters.")
    return value


def check_destination(workspaces, collection, destination, source=None):
    for workspace in workspaces:
        for existing, kind in entries(workspace, collection).items():
            if source and within(existing, source):
                continue
            if folded(existing) == folded(destination):
                detail = " (names differ only by case or Unicode spelling)" if existing != destination else ""
                raise ManagementError(f"An item already exists at {destination}{detail}.", "COLLISION")
            if kind == "file" and folded(destination).startswith(folded(existing) + "/"):
                raise ManagementError(f"A file occupies the destination folder {existing}.", "COLLISION")


def relocate(workspace, collection, old, new=None):
    for category in (["projects"] if collection == "projects" else ["files", "binaryFiles"]):
        workspace[category] = {
            remap(path, old, new) if new is not None else path: content
            for path, content in workspace[category].items()
            if new is not None or not within(path, old)
        }
    key = folder_key(collection)
    workspace[key] = [remap(path, old, new) if new is not None else path
                      for path in workspace[key] if new is not None or not within(path, old)]


def copy_entry(source, destination, collection, old, new):
    for category in (["projects"] if collection == "projects" else ["files", "binaryFiles"]):
        destination[category].update({remap(path, old, new): content
                                      for path, content in source[category].items() if within(path, old)})
    key = folder_key(collection)
    destination[key] = sorted(set(destination[key]) | {remap(path, old, new) for path in source[key] if within(path, old)})


def rewrite(workspace, collection, is_folder, old, new):
    kind = ("project_folder" if is_folder else "project") if collection == "projects" else ("folder" if is_folder else "file")
    for path, text in tuple(workspace["projects"].items()):
        try:
            workspace["projects"][path] = rewrite_references(text, kind, old, new)
        except ReferenceRewriteError as error:
            wrapped = ManagementError(f'Cannot update references in project "{path}": {error}', "REFACTOR_CONFLICT")
            wrapped.template_name = path
            wrapped.template_kind = "project_template"
            raise wrapped from error


def _read_file(path, total):
    # O_NOFOLLOW rejects a final-component symlink even if the Finder selection
    # changes between scanning and opening. Compare the inode after reading too.
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ManagementError(f"Only regular files can be imported: {path.name}.", "UNSAFE_PATH")
        if before.st_size + total[0] > MAX_IMPORT_BYTES:
            raise ManagementError("This import exceeds the 10 MB limit.", "TOO_LARGE")
        content = stream.read(MAX_IMPORT_BYTES - total[0] + 1)
        after = os.fstat(stream.fileno())
        current = path.lstat()
        if (before.st_ino, before.st_dev, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_dev, after.st_size, after.st_mtime_ns) or (after.st_ino, after.st_dev) != (current.st_ino, current.st_dev):
            raise ManagementError(f"A file changed while it was being imported: {path.name}. Try again.", "CONFLICT")
    total[0] += len(content)
    if total[0] > MAX_IMPORT_BYTES:
        raise ManagementError("This import exceeds the 10 MB limit.", "TOO_LARGE")
    return content


def normalize_finder_path(source):
    # Finder and macOS file dialogs may use these system aliases. Resolve only
    # their verified leading prefix, never an arbitrary user symlink.
    for alias, destination in ((Path("/tmp"), Path("/private/tmp")), (Path("/var"), Path("/private/var"))):
        if source == alias or source.is_relative_to(alias):
            if alias.is_symlink() and alias.resolve() == destination:
                source = destination / source.relative_to(alias)
            break
    return source


def read_import_paths(paths, library_root, asset_store=None, collection="files", metadata_only=False):
    if not isinstance(paths, list) or not paths or len(paths) > MAX_IMPORT_ENTRIES:
        raise ManagementError("Choose one or more files or folders to import.")
    total, count = [0], [0]
    groups = []
    for raw in paths:
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            raise ManagementError("Finder imports require absolute source paths.", "UNSAFE_PATH")
        source = normalize_finder_path(Path(raw))
        if source.is_symlink() or any(parent.is_symlink() for parent in source.parents):
            # No user-selected or user-created symbolic link is followed.
            raise ManagementError(f"Symbolic links cannot be imported: {source.name}.", "UNSAFE_PATH")
        resolved = source.resolve(strict=True)
        if resolved == library_root or resolved.is_relative_to(library_root) or library_root.is_relative_to(resolved):
            raise ManagementError("Use Move or Duplicate for items already in the library.", "UNSAFE_PATH")
        checked_path(source.name)
        group = []
        def visit(path, relative):
            count[0] += 1
            if count[0] > MAX_IMPORT_ENTRIES:
                raise ManagementError("An import may contain at most 10,000 entries.", "TOO_LARGE")
            checked_path(relative)
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise ManagementError(f"Symbolic links cannot be imported: {relative}.", "UNSAFE_PATH")
            if stat.S_ISDIR(mode):
                group.append({"path": relative, "kind": "folder"})
                for child in sorted(path.iterdir(), key=lambda item: item.name):
                    if child.name in {".DS_Store", "Thumbs.db"}:
                        continue
                    visit(child, relative + "/" + child.name)
            elif stat.S_ISREG(mode):
                if metadata_only:
                    group.append({"path": relative, "kind": "file"})
                    return
                binary = path.suffix.lower() in BINARY_EXTENSIONS or path.stat().st_size > MAX_IMPORT_BYTES
                if asset_store is not None and collection == "files" and not binary:
                    with path.open("rb") as stream:
                        sample = stream.read(8192)
                    try:
                        codecs.getincrementaldecoder("utf-8")().decode(sample, final=False)
                        binary = b"\0" in sample
                    except UnicodeDecodeError:
                        binary = True
                content = {"asset": asset_store.ingest(path)} if binary and asset_store is not None and collection == "files" else {"data": base64.b64encode(_read_file(path, total)).decode("ascii")}
                group.append({"path": relative, "kind": "file", **content, "mode": stat.S_IMODE(mode)})
            else:
                raise ManagementError(f"Unsupported import entry: {relative}.", "UNSAFE_PATH")
        visit(source, source.name)
        groups.append(group)
    return groups


def read_import_entries(values, asset_store=None):
    if not isinstance(values, list) or not values or len(values) > MAX_IMPORT_ENTRIES:
        raise ManagementError("An import needs between 1 and 10,000 entries.")
    paths = set()
    total = 0
    groups = {}
    for entry in values:
        if not isinstance(entry, dict) or entry.get("kind") not in ("file", "folder"):
            raise ManagementError("Invalid import entry.")
        path = checked_path(entry.get("path"))
        if path in paths:
            raise ManagementError(f"The import contains more than one item at {path}.", "COLLISION")
        paths.add(path)
        if entry["kind"] == "file" and "asset" in entry:
            if asset_store is None or "data" in entry:
                raise ManagementError("This import needs a valid binary asset store.")
            asset_store.resolve(entry["asset"])
        elif entry["kind"] == "file":
            data = entry.get("data")
            if not isinstance(data, str):
                raise ManagementError("Imported file content must be base64 data.")
            try:
                content = base64.b64decode(data, validate=True)
            except (ValueError, TypeError) as error:
                raise ManagementError(f"Invalid file data for {path}.") from error
            total += len(content)
            if total > MAX_IMPORT_BYTES:
                raise ManagementError("This import exceeds the 10 MB limit.", "TOO_LARGE")
        groups.setdefault(path.split("/", 1)[0], []).append({key: entry[key] for key in ("path", "kind", "data", "asset") if key in entry})
    return list(groups.values())


def _insert_file(workspace, collection, path, content):
    if collection == "projects":
        if not path.endswith((".yaml", ".yml")):
            raise ManagementError(f'Project templates must be YAML files: "{path}".')
        try:
            text = content.decode("utf-8")
            if "\0" in text:
                raise UnicodeError("NUL byte")
        except UnicodeError as error:
            raise ManagementError(f'Project template "{path}" is not UTF-8 text.') from error
        workspace["projects"][path] = text
        return
    try:
        text = content.decode("utf-8")
        binary = "\0" in text or PurePosixPath(path).suffix.lower() in BINARY_EXTENSIONS
    except UnicodeDecodeError:
        binary = True
    workspace["binaryFiles" if binary else "files"][path] = base64.b64encode(content).decode("ascii") if binary else text


def _import_matches(workspaces, collection, destination, is_folder):
    matches = {}
    identity = folded(destination)
    stem = folded(str(PurePosixPath(destination).with_suffix("")))
    for workspace in workspaces:
        for path, kind in entries(workspace, collection).items():
            same_project = (collection == "projects" and not is_folder and kind == "file"
                            and folded(str(PurePosixPath(path).with_suffix(""))) == stem)
            if folded(path) == identity or same_project:
                matches[path] = kind if matches.get(path) != "folder" else "folder"
            elif kind == "file" and identity.startswith(folded(path) + "/"):
                raise ManagementError(f"A file occupies the destination folder {path}.", "COLLISION")
    return matches


def import_groups(saved, draft, collection, target, groups, choices=None, review=False):
    for workspace in (saved, draft):
        if target and entries(workspace, collection).get(target) != "folder":
            # A folder created in an unsaved draft is a legitimate import target;
            # persist that folder with the new files, without saving other drafts.
            if entries(draft, collection).get(target) != "folder":
                raise ManagementError("The import destination folder no longer exists.", "NOT_FOUND")
    choices = {} if choices is None else choices
    if not isinstance(choices, dict) or any(not isinstance(path, str) or choice not in ("overwrite", "keep-both")
                                          for path, choice in choices.items()):
        raise ManagementError("Choose Overwrite or Keep Both for each import conflict.")
    roots, incoming_paths, incoming_stems = [], {}, {}
    original = (deepcopy(saved), deepcopy(draft))
    for index, group in enumerate(groups):
        top = group[0]["path"].split("/", 1)[0]
        root = next((entry for entry in group if entry["path"] == top), None)
        is_folder = root is None or root["kind"] == "folder"
        destination = f"{target}/{top}" if target else top
        item = (destination, is_folder, index)
        roots.append((group, top, is_folder, destination))
        incoming_paths.setdefault(folded(destination), []).append(item)
        if collection == "projects" and not is_folder:
            incoming_stems.setdefault(folded(str(PurePosixPath(destination).with_suffix(""))), []).append(item)
    def incoming_matches(destination, is_folder):
        matched = {item[2]: item for item in incoming_paths.get(folded(destination), [])}
        if collection == "projects" and not is_folder:
            stem = folded(str(PurePosixPath(destination).with_suffix("")))
            matched.update({item[2]: item for item in incoming_stems.get(stem, [])})
        return list(matched.values())
    imported, modes, conflicts, overwritten = [], {}, {}, []
    for group, top, is_folder, proposed in roots:
        matches = _import_matches(original, collection, proposed, is_folder)
        duplicates = incoming_matches(proposed, is_folder)
        duplicate = len(duplicates) > 1
        if matches or duplicate:
            existing = next(iter(matches), duplicates[0][0])
            existing_kind = "folder" if "folder" in matches.values() else matches.get(existing, "folder" if duplicates[0][1] else "file")
            can_overwrite = not is_folder and not duplicate and len(matches) == 1 and existing_kind == "file"
            conflict = {"path": proposed, "existingPath": existing, "existingKind": existing_kind,
                        "incomingKind": "folder" if is_folder else "file", "canOverwrite": can_overwrite}
            if duplicate:
                conflict["incomingDuplicate"] = True
            conflicts[proposed] = conflict
            choice = "keep-both" if review else choices.get(proposed)
            if choice is None:
                raise ManagementError(f'Choose Overwrite or Keep Both for "{proposed}" before importing.', "IMPORT_CONFLICT")
            if choice == "overwrite" and not can_overwrite:
                raise ManagementError(f'Cannot overwrite "{proposed}". Keep both items or cancel the import.', "IMPORT_CONFLICT")
        else:
            choice = None
            if proposed in choices:
                raise ManagementError("Import conflicts changed. Review the files again before importing.", "IMPORT_CONFLICT")
        destination = proposed
        if choice == "overwrite":
            # Keep the existing spelling so project references still resolve when
            # Finder supplies a case/Unicode alias or a .yml/.yaml counterpart.
            destination = existing
            for workspace in (saved, draft):
                relocate(workspace, collection, existing)
            overwritten.append(destination)
        elif choice == "keep-both":
            number, basename = 1, PurePosixPath(top)
            # Generated suffixes must not consume a later incoming name. This
            # keeps the review independent of earlier Overwrite/Keep Both choices.
            while (_import_matches((saved, draft), collection, destination, is_folder)
                   or destination != proposed and incoming_matches(destination, is_folder)):
                number += 1
                if number > MAX_IMPORT_ENTRIES:
                    raise ManagementError("Cannot find an available import name.", "COLLISION")
                suffix = f" ({number})"
                name = top + suffix if is_folder else basename.stem + suffix + basename.suffix
                destination = f"{target}/{name}" if target else name
        # Validate the complete incoming subtree before adding it. A file at
        # `a` plus another at `a/b` must fail instead of overwriting an entry.
        incoming = {"projects": {}, "files": {}, "binaryFiles": {}, "folders": [], "projectFolders": []}
        for entry in group:
            path = destination + entry["path"][len(top):]
            if entry["kind"] == "folder":
                incoming[folder_key(collection)].append(path)
            else:
                if "asset" in entry:
                    if collection != "files":
                        raise ManagementError("Project templates must be UTF-8 YAML text.")
                    incoming["binaryFiles"][path] = descriptor(entry["asset"])
                else:
                    # Native review scans names without reading/ingesting bytes.
                    _insert_file(incoming, collection, path, base64.b64decode(entry.get("data", ""), validate=True))
                if isinstance(entry.get("mode"), int):
                    modes[f"{collection}/{path}"] = entry["mode"] & 0o777
        incoming = canonical(incoming)
        for workspace in (saved, draft):
            for key in ("projects", "files", "binaryFiles"):
                workspace[key].update(incoming[key])
            for key in ("folders", "projectFolders"):
                workspace[key] = sorted(set(workspace[key]) | set(incoming[key]))
        imported.append(destination)
    if not review and set(choices) - set(conflicts):
        raise ManagementError("Import conflicts changed. Review the files again before importing.", "IMPORT_CONFLICT")
    return imported, modes, list(conflicts.values()), overwritten


def prepare_management(snapshot, session, operation, library_root, asset_store=None, review_import=False):
    if not isinstance(session, dict) or session.get("version") != 1 or not isinstance(session.get("state"), dict):
        raise ManagementError("Library management requires the current editor session.")
    if session.get("baseRevision") != snapshot["revision"]:
        raise ManagementError("The editor draft is based on an older library. Reload before reorganizing it.", "CONFLICT")
    if not isinstance(operation, dict) or operation.get("collection") not in ("projects", "files"):
        raise ManagementError("Choose a project or file-template library.")
    collection, kind = operation["collection"], operation.get("kind")
    if review_import and kind not in ("import_entries", "import_paths"):
        raise ManagementError("Only file imports can be reviewed.")
    saved = canonical(deepcopy(snapshot["workspace"]))
    result_session = deepcopy(session)
    state = result_session["state"]
    draft = canonical(state.get("workspace"))
    state["settings"] = validate_settings(state.get("settings"))
    # Details for the active project live in title/tokens until navigation. Save
    # them into the per-project map before a management action selects a copy.
    active_project = state.get("project")
    if isinstance(active_project, str) and active_project in draft["projects"]:
        details = state.get("projectDetails")
        if not isinstance(details, dict):
            details = {}
        state["projectDetails"] = {**details, active_project: {
            "title": state.get("title", ""), "tokens": deepcopy(state.get("tokens", {})),
        }}
    moves, deleted, imported, modes, overwritten = [], [], [], {}, []
    path = destination = None
    if kind in ("rename", "move", "duplicate", "delete"):
        path = checked_path(operation.get("path"))
        source_kind = entries(draft, collection).get(path)
        if source_kind is None:
            raise ManagementError(f'The item "{path}" no longer exists in this library.', "NOT_FOUND")
        saved_kind = entries(saved, collection).get(path)
        if saved_kind is not None and saved_kind != source_kind:
            raise ManagementError("The saved and draft item have different types. Save or discard the draft before moving it.", "CONFLICT")
        if kind == "delete":
            relocate(saved, collection, path)
            relocate(draft, collection, path)
            deleted.append({"collection": collection, "path": path})
        else:
            destination = checked_path(operation.get("destination"))
            if folded(path) == folded(destination) and path == destination:
                raise ManagementError("Choose a different name or destination.")
            if source_kind == "folder" and folded(destination).startswith(folded(path) + "/"):
                raise ManagementError("A folder cannot be moved or copied into itself.")
            check_destination((saved, draft), collection, destination, path if kind != "duplicate" else None)
            if kind == "duplicate":
                source = deepcopy(draft)
                copy_entry(source, saved, collection, path, destination)
                copy_entry(source, draft, collection, path, destination)
            else:
                relocate(saved, collection, path, destination)
                relocate(draft, collection, path, destination)
                for workspace in (saved, draft):
                    rewrite(workspace, collection, source_kind == "folder", path, destination)
                moves.append({"collection": collection, "from": path, "to": destination})
    elif kind in ("create_file", "create_folder"):
        destination = checked_path(operation.get("destination"))
        check_destination((saved, draft), collection, destination)
        for workspace in (saved, draft):
            if kind == "create_folder":
                workspace[folder_key(collection)].append(destination)
            else:
                content = operation.get("content")
                if not isinstance(content, str):
                    raise ManagementError("A new template needs text content.")
                workspace[collection][destination] = content
    elif kind in ("import_entries", "import_paths"):
        target = checked_path(operation.get("targetFolder", ""), root=True)
        groups = read_import_entries(operation.get("entries"), asset_store) if kind == "import_entries" else read_import_paths(operation.get("paths"), library_root, asset_store, collection, metadata_only=review_import)
        imported, modes, conflicts, overwritten = import_groups(saved, draft, collection, target, groups, operation.get("choices"), review=review_import)
        if review_import:
            return {"revision": snapshot["revision"], "conflicts": conflicts}
    else:
        raise ManagementError("Unknown library management operation.")
    saved, draft = canonical(saved), canonical(draft)
    state["workspace"] = draft
    tree_state = state.get("treeState")
    if isinstance(tree_state, dict):
        closed = tree_state.get(collection)
        if isinstance(closed, list) and all(isinstance(item, str) for item in closed):
            if kind in ("rename", "move"):
                tree_state[collection] = [remap(item, path, destination) for item in closed]
            elif kind == "delete":
                tree_state[collection] = [item for item in closed if not within(item, path)]
            elif kind == "duplicate":
                tree_state[collection] = closed + [remap(item, path, destination) for item in closed if within(item, path)]
        preview = tree_state.get("preview")
        if collection == "projects" and isinstance(preview, dict):
            if kind in ("rename", "move"):
                tree_state["preview"] = {remap(key, path, destination): value for key, value in preview.items()}
            elif kind == "delete":
                tree_state["preview"] = {key: value for key, value in preview.items() if not within(key, path)}
            elif kind == "duplicate":
                tree_state["preview"] = {**preview, **{remap(key, path, destination): deepcopy(value) for key, value in preview.items() if within(key, path)}}
    selection = "project" if collection == "projects" else "file"
    current = state.get(selection, "")
    if not isinstance(current, str):
        current = ""
    if kind in ("rename", "move"):
        state[selection] = remap(current, path, destination)
    elif kind == "delete" and within(current, path):
        state[selection] = next(iter(draft[collection]), "")
        if not state[selection] and collection == "files":
            state[selection] = next(iter(draft["binaryFiles"]), "")
    elif kind == "create_file" or kind == "duplicate" and source_kind == "file":
        state[selection] = destination
    if collection == "projects":
        details = state.get("projectDetails", {})
        if not isinstance(details, dict):
            details = {}
        if kind in ("rename", "move"):
            state["projectDetails"] = {remap(key, path, destination): value for key, value in details.items()}
        elif kind == "delete":
            state["projectDetails"] = {key: value for key, value in details.items() if not within(key, path)}
        elif kind == "duplicate":
            state["projectDetails"] = {**details, **{remap(key, path, destination): deepcopy(value) for key, value in details.items() if within(key, path)}}
        if state.get("project") != current and kind not in ("rename", "move"):
            active = state.get("projectDetails", {}).get(state.get("project"), {})
            state["title"] = active.get("title", "")
            state["tokens"] = active.get("tokens", {})
    result_session["dirty"] = saved != draft or snapshot["settings"] != state["settings"]
    result_session.pop("completedManagementId", None)
    if isinstance(session.get("managementId"), str) and session["managementId"]:
        result_session["completedManagementId"] = session["managementId"]
    return {"workspace": saved, "session": result_session, "pathMoves": moves,
            "deletedPaths": deleted, "importedPaths": imported, "overwrittenPaths": overwritten, "modes": modes}
