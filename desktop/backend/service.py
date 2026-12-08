"""Serialized durable library service, deliberately independent of previews.

Each save stages a complete library before swapping directories, with a recovery
journal and rollback. Original MakeProject roots are read only for explicit copy
imports. Python rendering uses a separate bounded child; saves never run there.
"""

import base64
import codecs
import contextlib
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import uuid

import yaml
from assets import AssetStore, BINARY_EXTENSIONS, sync_directory
from engine_adapter import error_record, validate_path, validate_settings, validate_workspace

MAX_REQUEST_BYTES = 16 * 1024 * 1024
GENERATION_TIMEOUT_SECONDS = 30
IGNORED = {".DS_Store", "Thumbs.db"}
DEFAULT_SETTINGS = {"python_preamble": "", "python_interpreter": "", "custom_tokens": {}}
EMPTY_WORKSPACE = {"projects": {}, "files": {}, "binaryFiles": {}, "folders": [], "projectFolders": []}


class ServiceError(ValueError):
    def __init__(self, message, code="INVALID_REQUEST"):
        super().__init__(message)
        self.code = code


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    temp = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        sync_directory(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def encoded_json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=4) + "\n").encode("utf-8")


def read_json(path, default=None):
    if not path.exists():
        return default
    if path.is_symlink():
        raise ServiceError(f"Cannot read a symbolic link in the library: {path.name}.", "UNSAFE_PATH")
    try:
        return json.loads(path.read_text())
    except (ValueError, UnicodeDecodeError) as error:
        raise ServiceError(f"Cannot read {path.name}: {error}", "INVALID_DATA") from error


def walk_files(root):
    if not root.exists():
        return
    if root.is_symlink() or not root.is_dir():
        raise ServiceError(f"Expected a real template directory: {root}.", "UNSAFE_PATH")
    for current, folders, files in os.walk(root, followlinks=False):
        folders[:] = sorted(name for name in folders if name not in IGNORED)
        for name in folders + sorted(files):
            if name in IGNORED:
                continue
            path = Path(current) / name
            if path.is_symlink():
                raise ServiceError(f"Symbolic links are not imported or saved: {path}.", "UNSAFE_PATH")
            if not path.is_dir() and not path.is_file():
                raise ServiceError(f"Unsupported library entry: {path}.", "UNSAFE_PATH")
            yield path


def read_workspace(projects, files, asset_store=None):
    workspace = {key: ({} if isinstance(value, dict) else []) for key, value in EMPTY_WORKSPACE.items()}
    modes = {}
    for category, root in (("projects", projects), ("files", files)):
        for path in walk_files(root):
            name = path.relative_to(root).as_posix()
            if path.is_dir():
                workspace["projectFolders" if category == "projects" else "folders"].append(name)
                continue
            modes[f"{category}/{name}"] = stat.S_IMODE(path.stat().st_mode)
            if asset_store is not None and category == "files":
                with path.open("rb") as stream:
                    sample = stream.read(8192)
                try:
                    codecs.getincrementaldecoder("utf-8")().decode(sample, final=False)
                    binary = b"\0" in sample or path.suffix.lower() in BINARY_EXTENSIONS or path.stat().st_size > 12 * 1024 * 1024
                except UnicodeDecodeError:
                    binary = True
                if binary:
                    workspace["binaryFiles"][name] = asset_store.ingest(path)
                    continue
                if path.stat().st_size > 12 * 1024 * 1024:
                    raise ServiceError(f"Text template {name} exceeds the 12 MiB editor limit.", "TOO_LARGE")
            content = path.read_bytes()
            if category == "projects":
                if not name.endswith((".yaml", ".yml")):
                    # Keep unexpected project-directory files rather than silently
                    # discard them during the first migration copy.
                    raise ServiceError(f"Unexpected file in project templates: {name}.", "INVALID_DATA")
                workspace["projects"][name] = content.decode("utf-8")
            else:
                try:
                    text = content.decode("utf-8")
                    if b"\0" in content or path.suffix.lower() in BINARY_EXTENSIONS:
                        raise UnicodeDecodeError("utf-8", b"\0", 0, 1, "binary")
                    workspace["files"][name] = text
                except UnicodeDecodeError:
                    workspace["binaryFiles"][name] = asset_store.ingest(path) if asset_store else base64.b64encode(content).decode("ascii")
    return validate_workspace(workspace), modes


def portable_preferences(preferences):
    """Translate the original app's four portable presentation preferences."""
    appearance = preferences.get("appearance_mode")
    if appearance not in ("system", "light", "dark"):
        legacy = preferences.get("dark_mode")
        appearance = ("dark" if legacy else "light") if isinstance(legacy, bool) else "system"
    def font(key):
        value = preferences.get(key)
        return value if type(value) is int and 8 <= value <= 36 else 12
    destination = Path.home()
    configured = preferences.get("project_generation_dir")
    if isinstance(configured, str) and configured.strip() and "\0" not in configured:
        candidate = Path(configured).expanduser()
        try:
            if candidate.is_absolute() and candidate.is_dir():
                destination = candidate.resolve()
        except OSError:
            pass
    return {"appearance": appearance, "fontSize": font("editor_font_size"),
            "uiFontSize": font("ui_font_size"), "defaultDestination": str(destination)}


class LibraryService:
    def __init__(self, root=None, production_root=None, *, migration_enabled=None, lab_root=None):
        self.root = Path(root or os.environ.get("MAKEPROJECT_LIBRARY_DIR") or os.environ.get("MAKEPROJECT_LAB_DATA_DIR") or Path.home() / "Library/Application Support/MakeProject Library").expanduser().absolute()
        self.production_root = Path(production_root or os.environ.get("MAKEPROJECT_PYQT_SOURCE_DIR") or Path.home() / "Library/Application Support/MakeProject").expanduser().absolute()
        # Explicit test roots never inspect the user's live Lab library.
        self.lab_root = Path(lab_root or os.environ.get("MAKEPROJECT_LAB_SOURCE_DIR") or self.production_root.parent / "MakeProject Lab").expanduser().absolute()
        self.migration_enabled = os.environ.get("MAKEPROJECT_MIGRATION_ENABLED") == "1" if migration_enabled is None else bool(migration_enabled)
        if self.root.is_symlink():
            raise ServiceError("The library data directory cannot be a symbolic link.", "UNSAFE_PATH")
        self.root = self.root.resolve()
        self.production_root = self.production_root.resolve()
        if self.root == self.production_root or self.root.is_relative_to(self.production_root) or self.production_root.is_relative_to(self.root):
            raise ServiceError("The library must be separate from MakeProject's working library.", "UNSAFE_PATH")
        self.bootstrap_root = self.root
        self._output_jobs = None
        self._quiesced = False
        self._revision_cache = {}
        self.assets = None
        from storage_locations import LibraryLocations
        self.locations = LibraryLocations(self)
        self.locations._validate_destination(self.root, allow_missing=True, strict_preferences=False)
        self.bootstrap_root.mkdir(parents=True, exist_ok=True)
        self._set_active_root(self.root)
        from legacy_migration import Migration
        self.migration = Migration(self)

    def _set_active_root(self, root):
        if root != self.root and self._output_jobs is not None:
            self._output_jobs.close()
            self._output_jobs = None
        if self.assets is None or self.assets.root.parent != root:
            if self.assets is not None:
                self.assets.close()
            self.assets = AssetStore(root)
        self.root = root
        self.current = self.root / "library"
        self.session_path = self.root / "session.json"
        self.journal = self.root / ".transaction.json"
        self.lock_path = self.root / ".service.lock"
        if self.lock_path.is_symlink():
            raise ServiceError("The library lock cannot be a symbolic link.", "UNSAFE_PATH")

    def close(self):
        self.assets.close()
        if self._output_jobs is not None:
            self._output_jobs.close()

    @contextlib.contextmanager
    def locked(self):
        if not self.root.is_dir() or self.root.is_symlink():
            raise ServiceError("The library folder is unavailable. Choose an existing library in Settings; it was not recreated.", "LOCATION_UNAVAILABLE")
        if self.lock_path.is_symlink():
            raise ServiceError("The library lock cannot be a symbolic link.", "UNSAFE_PATH")
        with self.lock_path.open("a+b") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                self._recover()
                if self.current.is_symlink() or self.session_path.is_symlink():
                    raise ServiceError("The library cannot contain linked storage paths.", "UNSAFE_PATH")
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    def _recover(self):
        from legacy_migration import recover
        recover(self)
        journal = read_json(self.journal)
        if not journal:
            return
        if not isinstance(journal, dict):
            raise ServiceError("The library recovery journal is invalid.", "INVALID_DATA")
        for key in ("keep_backup", "clear_session"):
            if key in journal and not isinstance(journal[key], bool):
                raise ServiceError("The library recovery flags are invalid.", "INVALID_DATA")
        if journal.get("clear_session") and (not journal.get("keep_backup") or "next_session" in journal or "previous_session" in journal):
            raise ServiceError("The library recovery flags conflict.", "INVALID_DATA")
        if "next_session" in journal and journal.get("next_session") == journal.get("previous_session"):
            raise ServiceError("The paired recovery sessions must be distinct.", "INVALID_DATA")
        for key, prefix in (("stage", ".stage-"), ("backup", ".previous-"),
                            ("next_session", ".session-"), ("previous_session", ".session-")):
            if key.endswith("session") and key not in journal:
                continue
            name = journal.get(key)
            if (not isinstance(name, str) or Path(name).name != name
                    or not name.startswith(prefix) or len(name) == len(prefix)):
                raise ServiceError("The library recovery journal is invalid.", "INVALID_DATA")
            path = self.root / name
            if path.is_symlink() or path.resolve().parent != self.root:
                raise ServiceError("The library recovery journal contains an unsafe path.", "INVALID_DATA")
        if ("next_session" in journal) != ("previous_session" in journal):
            raise ServiceError("The paired recovery session is incomplete.", "INVALID_DATA")
        stage, backup = self.root / journal["stage"], self.root / journal["backup"]
        installed = self.current.exists() and not stage.exists()
        if not self.current.exists() and backup.exists():
            os.replace(backup, self.current)
        elif installed:
            # The staged library was installed before interruption. Complete
            # its paired session before returning a readable snapshot.
            self._finish_transaction(journal, backup)
        if not installed and journal.get("previous_session"):
            # A crash can happen before publication, after the submitted draft
            # was staged but before its next autosave. Restore those latest
            # keystrokes together with the previous saved library.
            previous = self.root / journal["previous_session"]
            atomic_write(self.session_path, self._validated_session(previous))
        # Remove the journal before abandoned staging. Otherwise a crash after
        # rollback cleanup could look like a committed swap on the next launch.
        self.journal.unlink(missing_ok=True)
        if stage.exists():
            shutil.rmtree(stage)
        self._remove_session_staging(journal)

    def _remove_session_staging(self, journal):
        for key in ("next_session", "previous_session"):
            if key in journal:
                (self.root / journal[key]).unlink(missing_ok=True)

    def _validated_session(self, path):
        payload = read_json(path)
        if (not isinstance(payload, dict) or payload.get("version") != 1
                or not isinstance(payload.get("state"), dict)
                or not isinstance(payload.get("baseRevision"), str)):
            raise ServiceError("The pending recovery session is invalid.", "INVALID_DATA")
        validate_workspace(payload["state"].get("workspace"))
        validate_settings(payload["state"].get("settings"))
        return encoded_json(payload)

    def _finish_transaction(self, journal, backup):
        if journal.get("next_session"):
            pending = self.root / journal["next_session"]
            previous = self.root / journal["previous_session"]
            if not pending.is_file() or not previous.is_file():
                raise ServiceError("The paired recovery session is missing.", "INVALID_DATA")
            next_bytes = self._validated_session(pending)
            previous_bytes = self._validated_session(previous)
            if json.loads(next_bytes)["baseRevision"] != self._revision():
                raise ServiceError("The installed library changed during recovery. Its files and drafts have been preserved.", "CONFLICT")
            # Save the old draft before installing the replacement. Keep the
            # staged files until journal removal so recovery is repeatable.
            if backup.exists():
                atomic_write(backup / "recovered-session.json", previous_bytes)
            atomic_write(self.session_path, next_bytes)
        elif journal.get("clear_session"):
            self._archive_session(backup)
        if backup.exists():
            if journal.get("keep_backup"):
                self._retain_backup(backup)
            else:
                shutil.rmtree(backup)

    def _archive_session(self, backup):
        """Clear drafts only after their complete bytes are durably archived.

        Recovery repeats this step if import was interrupted after the library
        swap. A failed archive leaves the active session and journal intact.
        """
        if not self.session_path.exists():
            return
        if self.session_path.is_symlink() or backup.is_symlink():
            raise ServiceError("Recovery storage cannot be a symbolic link.", "UNSAFE_PATH")
        backup.mkdir(exist_ok=True)
        atomic_write(backup / "recovered-session.json", self.session_path.read_bytes())
        self.session_path.unlink()

    def _retain_backup(self, backup):
        backups = self.root / "backups"
        if backups.is_symlink():
            raise ServiceError("Backup storage cannot be a symbolic link.", "UNSAFE_PATH")
        backups.mkdir(exist_ok=True)
        name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        os.replace(backup, backups / name)

    def _revision(self, root=None):
        root = root or self.current
        paths = sorted(walk_files(root), key=lambda path: path.as_posix()) if root.exists() else []
        signature = []
        for path in paths:
            info = path.stat()
            signature.append((str(path.relative_to(root)), info.st_dev, info.st_ino, info.st_mode,
                              info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        cached = self._revision_cache.get(str(root))
        if cached is not None and cached[0] == signature:
            return cached[1]
        digest = hashlib.sha256()
        for path in paths:
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(b"\0D\0" if path.is_dir() else b"\0F\0")
            if path.is_file():
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
            digest.update(b"\0")
        result = digest.hexdigest()
        if len(self._revision_cache) > 32:
            self._revision_cache.clear()
        self._revision_cache[str(root)] = (signature, result)
        return result

    def _normalize_workspace(self, workspace, asset_store=None):
        asset_store = asset_store or self.assets
        from management import canonical
        workspace = canonical(workspace)
        for name, value in tuple(workspace["binaryFiles"].items()):
            if isinstance(value, str):
                value = asset_store.from_bytes(base64.b64decode(value, validate=True))
            path = asset_store.resolve(value)
            if Path(name).suffix.lower() not in BINARY_EXTENSIONS and value["size"] <= 12 * 1024 * 1024:
                try:
                    text = path.read_bytes().decode("utf-8")
                    if "\0" not in text:
                        workspace["files"][name] = text
                        del workspace["binaryFiles"][name]
                        continue
                except UnicodeDecodeError:
                    pass
            workspace["binaryFiles"][name] = value
        return workspace

    def _normalize_session(self, session, asset_store=None):
        if isinstance(session, dict) and isinstance(session.get("state"), dict) and isinstance(session["state"].get("workspace"), dict):
            session["state"]["workspace"] = self._normalize_workspace(session["state"]["workspace"], asset_store)
        return session

    def _snapshot(self):
        revision = self._revision()
        workspace, _ = read_workspace(self.current / "projects", self.current / "files", self.assets)
        metadata = read_json(self.current / "metadata.json", {})
        if not isinstance(metadata, dict):
            raise ServiceError("The library metadata is invalid.", "INVALID_DATA")
        settings = validate_settings(read_json(self.current / "settings.json", DEFAULT_SETTINGS))
        session = self._normalize_session(read_json(self.session_path))
        if self._revision() != revision:
            raise ServiceError("The library changed while loading. Try again; no files were replaced.", "CONFLICT")
        return {"workspace": workspace, "settings": settings, "revision": revision,
                "session": session, "root": str(self.root),
                "imported": bool(metadata.get("imported")), "location": self.locations.info()}

    def _commit(self, workspace, settings, expected=None, imported=False, keep_backup=False, extra=None, modes=None, replacement_session=None, previous_session=None):
        workspace = self._normalize_workspace(workspace)
        settings = validate_settings(settings)
        if replacement_session is not None:
            self._normalize_session(replacement_session)
            replacement_session["dirty"] = (replacement_session["state"]["workspace"] != workspace
                                            or replacement_session["state"].get("settings", {}) != settings)
        if expected is not None and expected != self._revision():
            raise ServiceError("Templates changed on disk. Reload the library before saving; your edits are still available.", "CONFLICT")
        stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=self.root))
        backup = self.root / (".previous-" + uuid.uuid4().hex)
        had_current = self.current.exists()
        old_modes = read_workspace(self.current / "projects", self.current / "files", self.assets)[1] if had_current else {}
        modes = modes or old_modes
        committed = False
        transaction = None
        session_files = []
        try:
            for name in ("projects", "files"):
                (stage / name).mkdir()
            entries = {f"projects/{name}": value.encode() for name, value in workspace["projects"].items()}
            entries.update({f"files/{name}": value.encode() for name, value in workspace["files"].items()})
            entries.update({f"files/{name}": value if isinstance(value, dict) else base64.b64decode(value) for name, value in workspace["binaryFiles"].items()})
            for category, folder_key in (("projects", "projectFolders"), ("files", "folders")):
                for name in workspace[folder_key]:
                    (stage / category / name).mkdir(parents=True, exist_ok=True)
            for name, value in entries.items():
                target = stage / name
                if isinstance(value, dict):
                    self.assets.materialize_snapshot(value, target)
                else:
                    atomic_write(target, value)
                target.chmod(modes.get(name, 0o644))
            atomic_write(stage / "settings.json", encoded_json(settings))
            previous_metadata = read_json(self.current / "metadata.json", {})
            atomic_write(stage / "metadata.json", encoded_json({**previous_metadata, "imported": imported}))
            original_preferences = extra if extra is not None else read_json(self.current / "imported-preferences.json")
            if original_preferences is not None:
                atomic_write(stage / "imported-preferences.json", encoded_json(original_preferences))
            if expected is not None and expected != self._revision():
                raise ServiceError("Templates changed while preparing the save. Nothing was replaced.", "CONFLICT")
            transaction = {"stage": stage.name, "backup": backup.name,
                           "keep_backup": keep_backup, "clear_session": keep_backup and replacement_session is None}
            if replacement_session is not None:
                # Include recovery state in the same journal as the directory
                # swap. Never expose a renamed library with old-path drafts.
                replacement_session["baseRevision"] = self._revision(stage)
                for key, value in (("next_session", replacement_session), ("previous_session", previous_session)):
                    pending = self.root / (".session-" + uuid.uuid4().hex)
                    session_files.append(pending)
                    payload = encoded_json(value)
                    if len(payload) > MAX_REQUEST_BYTES:
                        raise ServiceError("The recovery session exceeds the 16 MB limit.", "TOO_LARGE")
                    atomic_write(pending, payload)
                    transaction[key] = pending.name
            atomic_write(self.journal, encoded_json(transaction))
            if had_current:
                os.replace(self.current, backup)
            try:
                os.replace(stage, self.current)
                committed = True
            except BaseException:
                if backup.exists():
                    os.replace(backup, self.current)
                raise
            self._finish_transaction(transaction, backup)
            self.journal.unlink(missing_ok=True)
        except BaseException:
            if not committed and not backup.exists():
                self.journal.unlink(missing_ok=True)
            raise
        finally:
            if not self.journal.exists():
                if stage.exists():
                    shutil.rmtree(stage)
                for pending in session_files:
                    pending.unlink(missing_ok=True)

    def _review_import(self, request):
        from management import prepare_management
        expected = request.get("expectedRevision")
        if not isinstance(expected, str) or expected != self._revision():
            raise ServiceError("Templates changed on disk. Reload before importing; your draft is preserved.", "CONFLICT")
        return prepare_management(self._snapshot(), request.get("session"), request.get("operation"),
                                  self.root, asset_store=self.assets, review_import=True)

    def _manage(self, request):
        from management import prepare_management
        expected = request.get("expectedRevision")
        if not isinstance(expected, str) or expected != self._revision():
            raise ServiceError("Templates changed on disk. Reload before reorganizing the library; your draft is preserved.", "CONFLICT")
        before = self._snapshot()
        if (request.get("operation") or {}).get("kind") == "restore_deleted":
            from history_restore import prepare_restore
            prepared = prepare_restore(before, request.get("session"), request.get("operation"), self.root)
        else:
            prepared = prepare_management(before, request.get("session"), request.get("operation"), self.root, asset_store=self.assets)
        # The submitted session can contain keystrokes newer than its last
        # autosaved recovery file. Archive that exact session with deleted data.
        workspace, session = prepared.pop("workspace"), prepared["session"]
        if len(encoded_json({"workspace": workspace, "session": session})) > 30 * 1024 * 1024:
            raise ServiceError("This operation exceeds the library response limit. Nothing was changed.", "TOO_LARGE")
        _, modes = read_workspace(self.current / "projects", self.current / "files", self.assets)
        for move in prepared["pathMoves"]:
            prefix = move["collection"] + "/"
            old, new = prefix + move["from"], prefix + move["to"]
            modes = {new + name[len(old):] if name == old or name.startswith(old + "/") else name: mode
                     for name, mode in modes.items()}
        operation = request["operation"]
        if operation["kind"] == "delete":
            prefix = operation["collection"] + "/" + operation["path"]
            history_modes = {name: mode for name, mode in modes.items() if name == prefix or name.startswith(prefix + "/")}
            prepared["historyModes"] = history_modes
            session["completedHistoryModes"] = history_modes
        if operation["kind"] == "duplicate":
            prefix = operation["collection"] + "/"
            old, new = prefix + operation["path"], prefix + operation["destination"]
            modes.update({new + name[len(old):]: mode for name, mode in tuple(modes.items())
                          if name == old or name.startswith(old + "/")})
        modes.update(prepared.pop("modes", {}))
        self._commit(workspace, before["settings"], expected=expected, imported=before["imported"],
                     keep_backup=operation["kind"] in ("rename", "move", "delete", "restore_deleted") or bool(prepared.get("overwrittenPaths")),
                     replacement_session=session, previous_session=request["session"], modes=modes)
        after = self._snapshot()
        recovery = after["session"]
        # A draft already appears at top level. Do not send a third complete
        # workspace nested in snapshot.session for large binary libraries.
        after["session"] = None
        return {"snapshot": after, **prepared, "session": recovery}

    def _import(self):
        prefs_path = self.production_root / "preferences.yaml"
        if prefs_path.is_symlink():
            raise ServiceError("The source preferences cannot be a symbolic link.", "UNSAFE_PATH")
        preferences = yaml.safe_load(prefs_path.read_text()) if prefs_path.exists() else {}
        if preferences is None:
            preferences = {}
        if not isinstance(preferences, dict):
            raise ServiceError("MakeProject preferences must be a mapping.", "INVALID_DATA")
        def configured(key, default):
            value = preferences.get(key)
            return Path(value).expanduser().absolute() if isinstance(value, str) and value.strip() else default
        projects = configured("project_templates_dir", self.production_root / "project_templates")
        files = configured("file_templates_dir", self.production_root / "file_templates")
        tokens_path = configured("custom_tokens_path", self.production_root / "custom_tokens.yaml")
        for source in (projects, files, tokens_path):
            if source.is_symlink() or source.resolve().is_relative_to(self.root.resolve()) or self.root.resolve().is_relative_to(source.resolve()):
                raise ServiceError("Source library locations must be separate from the new library storage and cannot be symbolic links.", "UNSAFE_PATH")
        if not projects.is_dir() and not files.is_dir():
            raise ServiceError("No MakeProject library was found to copy.", "NOT_FOUND")
        workspace, modes = read_workspace(projects, files, self.assets)
        tokens = yaml.safe_load(tokens_path.read_text()) if tokens_path.exists() else {}
        if tokens is None:
            tokens = {}
        if not isinstance(tokens, dict):
            raise ServiceError("The custom token file must be a mapping.", "INVALID_DATA")
        from makeproject.library import _normalize_custom_token
        settings = {"python_preamble": preferences.get("python_preamble", ""),
                    "python_interpreter": preferences.get("python_interpreter_path", ""),
                    "custom_tokens": {str(key): _normalize_custom_token(value) for key, value in tokens.items()}}
        # Leave room for draft state and bridge framing within the request limit.
        if len(encoded_json({"workspace": workspace, "settings": settings})) > MAX_REQUEST_BYTES - 1024 * 1024:
            raise ServiceError("The text and settings in this library exceed the 15 MiB editor limit. Your existing library was not changed.", "TOO_LARGE")
        # Keep unknown preferences as archival data, never as live path settings.
        self._commit(workspace, settings, expected=self._revision(), imported=True,
                     keep_backup=True, extra=json.loads(json.dumps(preferences, default=str)), modes=modes)
        return {**self._snapshot(), "uiPreferences": portable_preferences(preferences)}

    def handle(self, request):
        if not isinstance(request, dict) or request.get("version") != 1:
            raise ServiceError("Unsupported library protocol version.")
        if request.get("action") == "validate":
            # Pure validation must not create files or run recovery mutations.
            return validate_workspace(request.get("workspace"))
        # Serialize routing and writes across hosts, including a host that still
        # has the previous location open. Never adopt its stale autosave there.
        with self.locations.routing_lock():
            self.locations.check_request(request)
            action = request.get("action")
            from storage_locations import MUTATIONS
            if self._quiesced and action in MUTATIONS and action != "resume_update":
                raise ServiceError("The app is preparing an update. Try again after it finishes.", "UPDATE_IN_PROGRESS")
            if action == "get_location":
                return self.locations.info()
            if action == "configure_location" and not self.root.is_dir():
                return self.locations.configure(request)
            with self.locked():
                if action == "configure_location":
                    return self.locations.configure(request)
                if self.locations.route["token"] and not self.locations.available():
                    raise ServiceError("The configured library is unavailable. Choose an existing library in Settings; it was not recreated.", "LOCATION_UNAVAILABLE")
                return self._handle_current(request)

    def _handle_current(self, request):
        action = request.get("action")
        if action == "migration_status":
            return self.migration.status()
        if action == "migrate_legacy":
            return self.migration.migrate(request)
        if self.migration_enabled and not self.current.exists():
            from storage_locations import MUTATIONS
            if (action == "load" or action in MUTATIONS) and self.migration.status()["required"]:
                raise ServiceError("Review your existing library before starting MakeProject. Your original files have not been changed.", "MIGRATION_REQUIRED")
        if action == "revision":
            return {"revision": self._revision(), "location": self.locations.info()}
        if action == "prepare_update":
            if (self._output_jobs and self._output_jobs.has_active_jobs()) or self.locations._has_live_output(self.root):
                raise ServiceError("Finish or cancel the active output job before updating.", "OUTPUT_BUSY")
            self._quiesced = True
            return {"ready": True}
        if action == "resume_update":
            self._quiesced = False
            return {"ready": True}
        if action.startswith("asset_upload_"):
            return self.assets.upload(request)
        if action == "media_preview":
            from media_preview import render_media
            value = request.get("asset")
            if isinstance(value, dict):
                return render_media(self.assets.resolve(value), name=request.get("name", ""),
                                    page=request.get("page", 1), max_edge=request.get("maxEdge", 1600))
            if not isinstance(value, str):
                raise ServiceError("Choose a binary file to preview.")
            with tempfile.TemporaryDirectory(prefix="makeproject-media-") as temporary:
                path = Path(temporary) / "source"
                path.write_bytes(base64.b64decode(value, validate=True))
                return render_media(path, name=request.get("name", ""), page=request.get("page", 1), max_edge=request.get("maxEdge", 1600))
        if action == "resolve_library_path":
            return self.locations.resolve(request)
        if action in {"generation_start", "export_start", "output_status", "output_commit", "output_cancel"}:
            if self._output_jobs is None:
                from output_jobs import OutputJobs
                self._output_jobs = OutputJobs(self.root, protected_roots=[self.bootstrap_root, *self.locations._protected_roots()])
            if action in {"generation_start", "export_start"}:
                return self._output_jobs.start(request, raw=action == "export_start")
            if action == "output_status":
                return self._output_jobs.status(request.get("jobId"))
            if action == "output_commit":
                return self._output_jobs.commit(request.get("jobId"), request.get("choices"))
            return self._output_jobs.cancel(request.get("jobId"))
        if action == "load":
            if self.locations.route["token"]:
                self.locations._valid_library(self.root)
            newly_created = not self.current.exists()
            if newly_created:
                self._commit(request.get("seed") or EMPTY_WORKSPACE, DEFAULT_SETTINGS)
            return {**self._snapshot(), "newlyCreated": newly_created}
        if action == "save":
            expected = request.get("expectedRevision")
            if not isinstance(expected, str):
                raise ServiceError("Saving requires the current library revision.")
            settings = request.get("settings", read_json(self.current / "settings.json", DEFAULT_SETTINGS))
            metadata = read_json(self.current / "metadata.json", {})
            self._commit(request.get("workspace"), settings, expected=expected, imported=bool(metadata.get("imported")))
            return self._snapshot()
        if action == "session":
            state = request.get("state")
            if not isinstance(state, dict):
                raise ServiceError("A recovery session must be an object.")
            self._normalize_session(state)
            payload = encoded_json(state)
            if len(payload) > MAX_REQUEST_BYTES:
                raise ServiceError("The recovery session exceeds the 16 MB limit.")
            atomic_write(self.session_path, payload)
            return {"saved": True}
        if action == "review_import":
            return self._review_import(request)
        if action == "manage":
            return self._manage(request)
        if action == "import_production":
            return self._import()
        if action == "generate":
            return generate(request.get("request"), request.get("destination"), self.root,
                            protected_roots=[self.bootstrap_root, *self.locations._protected_roots()])
        raise ServiceError("Unknown library action.")


def render_generation(request, asset_root=None):
    if not isinstance(request, dict):
        raise ServiceError("Generation requires a template snapshot.")
    command = [sys.executable, "--render-generation"] if getattr(sys, "frozen", False) else [sys.executable, "-u", str(Path(__file__).with_name("worker.py")), "--render-generation"]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, start_new_session=True,
                               env={**os.environ, **({"MAKEPROJECT_LAB_ASSET_ROOT": str(asset_root)} if asset_root else {})})
    try:
        output, _ = process.communicate(json.dumps(request) + "\n", timeout=GENERATION_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise ServiceError("Python generation exceeded 30 seconds. No output files were written.", "TIMEOUT") from error
    if process.returncode != 0:
        raise ServiceError("The generation renderer stopped before producing output.", "RENDER_FAILED")
    try:
        result = json.loads(output)
    except ValueError as error:
        raise ServiceError("The generation renderer returned invalid output.", "RENDER_FAILED") from error
    if "error" in result:
        error = ServiceError(result["error"]["message"], "TEMPLATE_ERROR")
        for attribute in ("line", "template_name", "template_line", "template_kind"):
            if attribute in result["error"]:
                setattr(error, attribute, result["error"][attribute])
        raise error
    return result["tree"]


def generate(request, destination, library_root, protected_roots=()):
    if not isinstance(destination, str) or not destination or "\0" in destination:
        raise ServiceError("Choose a generation destination.")
    target = Path(destination).expanduser()
    if not target.is_absolute() or not target.is_dir():
        raise ServiceError("The generation destination must be an existing absolute folder.")
    if target.is_symlink():
        raise ServiceError("Generation cannot write through symbolic links.", "UNSAFE_PATH")
    target = target.resolve()
    from storage_locations import folded
    reserved = [folded(Path(root).resolve()) for root in (library_root, *protected_roots)]
    if any(folded(target) == root or folded(target).startswith(root + "/") for root in reserved):
        raise ServiceError("Choose a destination outside the library.", "UNSAFE_PATH")
    tree = render_generation(request, library_root)
    assets = AssetStore(library_root)
    asset_outputs = {}
    from makeproject.template_engine import FileNode, generate_project
    def convert(node, parent=""):
        validate_path(node["name"])
        if "/" in node["name"]:
            raise ServiceError("Generated names cannot contain path separators.", "UNSAFE_PATH")
        relative = parent + "/" + node["name"] if parent else node["name"]
        if node["kind"] == "folder":
            return FileNode(name=node["name"], is_folder=True, children=[convert(child, relative) for child in node.get("children", [])])
        if "asset" in node:
            assets.resolve(node["asset"])
            asset_outputs[relative] = node["asset"]
        content = base64.b64decode(node["dataUrl"].split(",", 1)[1]) if "dataUrl" in node else node.get("content", "")
        return FileNode(name=node["name"], content=content)
    root = FileNode(name="", is_folder=True, children=[convert(node) for node in tree])
    def paths(nodes, parent=Path()):
        for node in nodes:
            path = parent / node.name
            yield path, node.is_folder
            yield from paths(node.children, path)
    planned = list(paths(root.children))
    if len({str(path).casefold() for path, _ in planned}) != len(planned):
        raise ServiceError("Generated files have duplicate or case-conflicting paths.", "FILE_EXISTS")
    for path, _ in planned:
        output = folded(target / path)
        if any(output == root or output.startswith(root + "/") for root in reserved):
            raise ServiceError("Generated files cannot enter a library or its control folder.", "UNSAFE_PATH")
        if (target / path).exists() or (target / path).is_symlink():
            raise ServiceError(f'Output already exists: "{path}". Choose another destination to preserve existing files.', "FILE_EXISTS")
    stage = Path(tempfile.mkdtemp(prefix=".makeproject-stage-", dir=target))
    created = []
    try:
        success, message = generate_project(root, stage)
        if not success:
            raise ServiceError(message, "GENERATION_FAILED")
        for relative, value in asset_outputs.items():
            assets.copy(value, stage / relative)
        for relative, folder in planned:
            output = target / relative
            if folder:
                output.mkdir()
            else:
                # Hard-link publication is atomic and fails if another process
                # creates the path after preflight; it never overwrites a file.
                os.link(stage / relative, output)
            created.append((output, folder, output.stat().st_ino))
    except BaseException:
        for output, folder, inode in reversed(created):
            try:
                if output.stat().st_ino == inode:
                    output.rmdir() if folder else output.unlink()
            except (FileNotFoundError, OSError):
                pass
        raise
    finally:
        shutil.rmtree(stage)
    return {"destination": str(target), "files": [str(path) for path, folder in planned if not folder]}


def main():
    service = LibraryService()
    try:
        for line in sys.stdin.buffer:
            try:
                if len(line) > MAX_REQUEST_BYTES:
                    raise ServiceError("Library request exceeds the 16 MB limit.")
                request = json.loads(line)
                response = {"ok": True, "data": service.handle(request)}
            except Exception as error:
                response = {"ok": False, "error": error_record(error)}
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    finally:
        service.close()


if __name__ == "__main__":
    main()
