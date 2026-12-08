"""Restore only a deleted subtree, preserving unrelated saved files and drafts."""
from copy import deepcopy

from management import ManagementError, canonical, check_destination, checked_path, entries, folder_key, within
from engine_adapter import validate_settings


def _fragment(value, collection, path):
    if not isinstance(value, dict):
        raise ManagementError("The deleted item is unavailable in this history entry.")
    allowed = {collection, folder_key(collection)}
    if collection == "files":
        allowed.add("binaryFiles")
    for key in ("projects", "files", "binaryFiles", "folders", "projectFolders"):
        content = value.get(key, [] if key in ("folders", "projectFolders") else {})
        if key not in allowed and content:
            raise ManagementError("A history entry cannot restore a different library collection.")
        if not isinstance(content, (dict, list)) or any(not isinstance(name, str) or not within(name, path) for name in content):
            raise ManagementError("A history entry cannot restore items outside the deleted path.")
    return canonical(value)


def prepare_restore(snapshot, session, operation, library_root):
    if not isinstance(session, dict) or session.get("version") != 1 or not isinstance(session.get("state"), dict):
        raise ManagementError("Restoring requires the current editor session.")
    if session.get("baseRevision") != snapshot["revision"]:
        raise ManagementError("The library changed. Reload before restoring deleted items.", "CONFLICT")
    collection = operation.get("collection")
    if collection not in ("projects", "files"):
        raise ManagementError("Choose a project or file-template library.")
    path = checked_path(operation.get("path"))
    saved_fragment = _fragment(operation.get("saved"), collection, path)
    draft_fragment = _fragment(operation.get("draft"), collection, path)
    if path not in entries(draft_fragment, collection):
        raise ManagementError("The deleted item has no recoverable content.")
    saved = canonical(snapshot["workspace"])
    result_session = deepcopy(session)
    state = result_session["state"]
    draft = canonical(state.get("workspace"))
    state["settings"] = validate_settings(state.get("settings"))
    check_destination((saved, draft), collection, path)
    categories = [collection] + (["binaryFiles"] if collection == "files" else [])
    for target, source in ((saved, saved_fragment), (draft, draft_fragment)):
        for key in categories:
            target[key].update(source[key])
        key = folder_key(collection)
        target[key] = sorted(set(target[key]) | set(source[key]))
    state["workspace"] = canonical(draft)
    details = operation.get("projectDetails", {})
    if collection == "projects" and isinstance(details, dict):
        restored_details = {name: value for name, value in details.items()
                            if isinstance(name, str) and within(name, path) and name in draft["projects"]
                            and isinstance(value, dict) and isinstance(value.get("title"), str)
                            and isinstance(value.get("tokens"), dict)
                            and all(isinstance(k, str) and isinstance(v, str) for k, v in value["tokens"].items())}
        prior_details = state.get("projectDetails")
        state["projectDetails"] = {**(prior_details if isinstance(prior_details, dict) else {}), **restored_details}
    selected = operation.get("selection")
    if isinstance(selected, str) and within(selected, path) and entries(draft, collection).get(selected) == "file":
        state["project" if collection == "projects" else "file"] = selected
        if collection == "projects":
            active = state.get("projectDetails", {}).get(selected, {})
            state["title"], state["tokens"] = active.get("title", ""), active.get("tokens", {})
    state_tree = state.get("treeState")
    if not isinstance(state_tree, dict):
        state_tree = state["treeState"] = {"preview": {}}
    old_tree = operation.get("treeState", {})
    if isinstance(old_tree, dict):
        closed = old_tree.get(collection)
        if isinstance(closed, list):
            previous = state_tree.get(collection, [])
            previous = previous if isinstance(previous, list) and all(isinstance(item, str) for item in previous) else []
            state_tree[collection] = list(dict.fromkeys(previous + [item for item in closed if isinstance(item, str) and within(item, path)]))
        if collection == "projects" and isinstance(old_tree.get("preview"), dict):
            previous = state_tree.get("preview")
            state_tree["preview"] = {**(previous if isinstance(previous, dict) else {}), **{
                name: closed for name, closed in old_tree["preview"].items()
                if isinstance(name, str) and within(name, path) and isinstance(closed, list)
                and all(isinstance(item, str) for item in closed)}}
    modes = operation.get("modes", {})
    prefix = collection + "/"
    modes = {name: mode for name, mode in modes.items()
             if isinstance(name, str) and name.startswith(prefix) and within(name[len(prefix):], path)
             and isinstance(mode, int) and not isinstance(mode, bool) and 0 <= mode <= 0o777} if isinstance(modes, dict) else {}
    result_session["dirty"] = canonical(saved) != state["workspace"] or snapshot["settings"] != state["settings"]
    if isinstance(session.get("managementId"), str):
        result_session["completedManagementId"] = session["managementId"]
    return {"workspace": canonical(saved), "session": result_session, "pathMoves": [], "deletedPaths": [], "modes": modes}
