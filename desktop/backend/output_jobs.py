"""Cancellable, snapshot-based exports, isolated from durable library writes.

Rendering happens once before review. Publication uses exclusive links and moves
approved originals into a private rollback directory; it never recursively
replaces a directory. A failed rollback keeps originals for manual recovery.
"""

import base64
from assets import AssetStore, descriptor
import contextlib
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid

from engine_adapter import error_record, validate_path, validate_workspace

TIMEOUT_SECONDS = 30
MAX_ENTRIES = 10000
MAX_BYTES = 64 * 1024 * 1024
REVIEW_TTL_SECONDS = 15 * 60
TERMINAL = {"complete", "cancelled", "error"}


class OutputError(ValueError):
    def __init__(self, message, code="INVALID_REQUEST"):
        super().__init__(message)
        self.code = code


class Cancelled(Exception):
    pass


def folded(value):
    return unicodedata.normalize("NFC", value).casefold()


def check_cancelled(event):
    if event.is_set():
        raise Cancelled()


def record_recovery(transaction_fd, record):
    """Keep original-to-output mappings usable after an abrupt process exit."""
    descriptor = os.open("recovery.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,
                         0o600, dir_fd=transaction_fd)
    with os.fdopen(descriptor, "w") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def render(request, cancelled, asset_root=None):
    """Use a separate process so Python snippets can be stopped safely."""
    if not isinstance(request, dict):
        raise OutputError("Generation requires a template snapshot.")
    command = [sys.executable, "--render-generation"] if getattr(sys, "frozen", False) else [
        sys.executable, "-u", str(Path(__file__).with_name("worker.py")), "--render-generation"]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, start_new_session=True,
                               env={**os.environ, **({"MAKEPROJECT_LAB_ASSET_ROOT": str(asset_root)} if asset_root else {})})
    started = time.monotonic()
    payload = json.dumps(request) + "\n"
    try:
        while True:
            check_cancelled(cancelled)
            if time.monotonic() - started > TIMEOUT_SECONDS:
                raise OutputError("Python generation exceeded 30 seconds. No output files were written.", "TIMEOUT")
            try:
                output, _ = process.communicate(payload, timeout=0.05)
                break
            except subprocess.TimeoutExpired:
                payload = None
        check_cancelled(cancelled)
        if process.returncode != 0:
            raise OutputError("The generation renderer stopped before producing output.", "RENDER_FAILED")
        if len(output.encode("utf-8")) > MAX_BYTES:
            raise OutputError("Generated output exceeds the 64 MB export limit.", "TOO_LARGE")
        try:
            result = json.loads(output)
        except ValueError as error:
            raise OutputError("The generation renderer returned invalid output.", "RENDER_FAILED") from error
        if "error" in result:
            record = result["error"]
            error = OutputError(record["message"], "TEMPLATE_ERROR")
            for key in ("line", "template_name", "template_line", "template_kind"):
                if key in record:
                    setattr(error, key, record[key])
            raise error
        return result["tree"]
    finally:
        if process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate()


def generated_entries(tree, selected_path=None):
    """Flatten a rendered tree while keeping a selected item's basename."""
    if not isinstance(tree, list):
        raise OutputError("The renderer returned an invalid file tree.", "INVALID_DATA")
    if selected_path is not None:
        validate_path(selected_path)
        def find(nodes, parent=""):
            for node in nodes:
                path = f"{parent}/{node['name']}" if parent else node["name"]
                if path == selected_path:
                    return node
                found = find(node.get("children", []), path)
                if found is not None:
                    return found
            return None
        selected = find(tree)
        if selected is None:
            raise OutputError("That generated item no longer exists. Refresh the preview and try again.", "NOT_FOUND")
        tree = [selected]
    entries = []
    def flatten(nodes, parent=""):
        for node in nodes:
            name = node.get("name")
            validate_path(name)
            if "/" in name:
                raise OutputError("Generated names cannot contain path separators.", "UNSAFE_PATH")
            path = f"{parent}/{name}" if parent else name
            kind = node.get("kind")
            if kind == "folder":
                entries.append({"path": path, "kind": kind})
                flatten(node.get("children", []), path)
            elif kind == "file":
                if "asset" in node:
                    entries.append({"path": path, "kind": kind, "asset": descriptor(node["asset"])})
                else:
                    data = base64.b64decode(node["dataUrl"].split(",", 1)[1], validate=True) if "dataUrl" in node else node.get("content", "").encode("utf-8")
                    entries.append({"path": path, "kind": kind, "data": data})
            else:
                raise OutputError("The renderer returned an invalid file kind.", "INVALID_DATA")
    flatten(tree)
    return entries


def exported_entries(workspace, collection, selected_path):
    workspace = validate_workspace(workspace)
    if collection not in ("projects", "files"):
        raise OutputError("Choose the project or file template library.")
    validate_path(selected_path)
    contents = {path: value.encode("utf-8") for path, value in workspace[collection].items()}
    if collection == "files":
        contents.update({path: value if isinstance(value, dict) else base64.b64decode(value, validate=True) for path, value in workspace["binaryFiles"].items()})
    folders = set(workspace["projectFolders" if collection == "projects" else "folders"])
    for path in [*contents, *folders]:
        folders.update(str(parent) for parent in PurePosixPath(path).parents if str(parent) != ".")
    paths = [path for path in contents.keys() | folders if path == selected_path or path.startswith(selected_path + "/")]
    if not paths:
        raise OutputError("That library item no longer exists.", "NOT_FOUND")
    parent = PurePosixPath(selected_path).parent
    return [{"path": str(PurePosixPath(path).relative_to(parent)),
             "kind": "folder" if path in folders else "file",
             **({"asset" if isinstance(contents[path], dict) else "data": contents[path]} if path in contents else {})}
            for path in sorted(paths, key=lambda item: (len(PurePosixPath(item).parts), item))]


def validate_entries(entries):
    if len(entries) > MAX_ENTRIES:
        raise OutputError("An export may contain at most 10,000 files and folders.", "TOO_LARGE")
    names = {}
    total = 0
    for entry in entries:
        path = entry["path"]
        validate_path(path)
        key = folded(path)
        if key in names:
            raise OutputError(f'Output has duplicate or case-conflicting paths: "{path}".', "FILE_EXISTS")
        names[key] = entry["kind"]
        for parent in PurePosixPath(path).parents:
            if str(parent) != "." and names.get(folded(str(parent))) != "folder":
                raise OutputError(f'Output has an invalid parent folder: "{path}".', "INVALID_DATA")
        total += len(entry.get("data", b""))
    if total > MAX_BYTES:
        raise OutputError("Generated output exceeds the 64 MB export limit.", "TOO_LARGE")
    return entries


@contextlib.contextmanager
def directory_fd(root_fd, path="", identities=None):
    descriptor = os.dup(root_fd)
    try:
        prefix = []
        for name in PurePosixPath(path).parts:
            next_descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
            prefix.append(name)
            if identities is not None:
                info = os.fstat(descriptor)
                if identities.get("/".join(prefix)) != ("folder", info.st_dev, info.st_ino):
                    raise OutputError("A destination folder changed during export.", "DESTINATION_CHANGED")
        yield descriptor
    finally:
        os.close(descriptor)


def fingerprint_at(parent_fd, name):
    try:
        info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise OutputError(f'Cannot export onto a symbolic link or special file: "{name}".', "UNSAFE_PATH")
    if stat.S_ISDIR(info.st_mode):
        return ("folder", info.st_dev, info.st_ino)
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_fd)
    with os.fdopen(descriptor, "rb") as stream:
        actual = os.fstat(stream.fileno())
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        after = os.fstat(stream.fileno())
    if (info.st_ino, info.st_dev, info.st_mtime_ns, info.st_size) != (actual.st_ino, actual.st_dev, actual.st_mtime_ns, actual.st_size) or (actual.st_mtime_ns, actual.st_size) != (after.st_mtime_ns, after.st_size):
        raise OutputError(f'Output changed while it was being inspected: "{name}".', "DESTINATION_CHANGED")
    return ("file", actual.st_dev, actual.st_ino, actual.st_size, actual.st_mtime_ns, stat.S_IMODE(actual.st_mode), digest)


def matching_name(parent_fd, wanted):
    matches = [name for name in os.listdir(parent_fd) if folded(name) == folded(wanted)]
    if len(matches) > 1:
        raise OutputError(f'Destination contains ambiguous case variants of "{wanted}".', "FILE_EXISTS")
    return matches[0] if matches else wanted


def inspect_entries(root_fd, entries):
    plans = []
    parent_paths = {"": ""}
    for entry in entries:
        path = PurePosixPath(entry["path"])
        parent = str(path.parent) if str(path.parent) != "." else ""
        actual_parent = parent_paths.get(parent)
        actual_name = path.name
        snapshot = None
        if actual_parent is not None:
            with directory_fd(root_fd, actual_parent) as descriptor:
                actual_name = matching_name(descriptor, path.name)
                snapshot = fingerprint_at(descriptor, actual_name)
        actual_path = str(PurePosixPath(actual_parent or parent) / actual_name)
        plans.append({"path": entry["path"], "actual": actual_path, "fingerprint": snapshot})
        parent_paths[entry["path"]] = actual_path if snapshot and snapshot[0] == "folder" else None
    return plans


def conflicts_for(entries, plans):
    return [{"path": entry["path"], "existingKind": plan["fingerprint"][0],
             "incomingKind": entry["kind"],
             "canOverwrite": plan["fingerprint"][0] == entry["kind"] == "file"}
            for entry, plan in zip(entries, plans)
            if plan["fingerprint"] and not (plan["fingerprint"][0] == entry["kind"] == "folder")]


class OutputJobs:
    def __init__(self, library_root, protected_roots=()):
        self.library_root = Path(library_root).resolve()
        self.protected_roots = [self.library_root, *[Path(root).resolve() for root in protected_roots]]
        self.jobs = {}
        self.lock = threading.RLock()
        self.closed = False
        self._clean_abandoned_snapshots()

    def has_active_jobs(self):
        with self.lock:
            self._expire()
            return any(job["state"] not in TERMINAL for job in self.jobs.values())

    def _clean_abandoned_snapshots(self):
        # A different browser/native service may use the same directory. Only
        # remove a marked snapshot when its owning process no longer exists.
        for stage in self.library_root.glob(".output-*"):
            if stage.is_symlink() or not stage.is_dir():
                continue
            try:
                owner = json.loads((stage / "owner.json").read_text())
                if owner.get("purpose") != "makeproject-output-snapshot-v1" or not isinstance(owner.get("pid"), int) or owner["pid"] <= 0:
                    continue
                try:
                    os.kill(owner["pid"], 0)
                except ProcessLookupError:
                    shutil.rmtree(stage)
            except (OSError, ValueError):
                continue

    def _expire(self):
        for job in self.jobs.values():
            if job["state"] == "review" and time.monotonic() - job["lastAccess"] > REVIEW_TTL_SECONDS:
                job["cancelled"].set()
                self._finish(job, "cancelled")

    def _guard_paths(self, job, paths):
        reserved = [folded(str(root)) for root in self.protected_roots]
        for relative in paths:
            output = folded(str(Path(job["destination"]) / relative))
            if any(output == root or output.startswith(root + "/") for root in reserved):
                raise OutputError("Exported files cannot enter the library. Choose another destination.", "UNSAFE_PATH")

    def _status(self, job):
        return deepcopy({key: job[key] for key in ("jobId", "state", "progress", "conflicts", "destination", "files", "error") if key in job})

    def _get(self, identifier):
        if not isinstance(identifier, str) or identifier not in self.jobs:
            raise OutputError("This export is no longer available. Start it again.", "NOT_FOUND")
        return self.jobs[identifier]

    def _destination(self, destination):
        if not isinstance(destination, str) or not destination or "\0" in destination:
            raise OutputError("Choose an export destination.")
        target = Path(destination).expanduser()
        if not target.is_absolute() or not target.is_dir() or target.is_symlink():
            raise OutputError("The export destination must be an existing folder, not a symbolic link.", "UNSAFE_PATH")
        target = target.resolve()
        if any(folded(str(target)) == folded(str(root)) or folded(str(target)).startswith(folded(str(root)) + "/") for root in self.protected_roots):
            raise OutputError("Choose a destination outside the library.", "UNSAFE_PATH")
        return target

    def start(self, request, raw=False):
        target = self._destination(request.get("destination"))
        # Copy caller-owned values before starting the worker thread.
        payload = deepcopy(request)
        with self.lock:
            self._expire()
            if self.closed:
                raise OutputError("The output service is closing.", "CLOSING")
            if sum(job["state"] not in TERMINAL for job in self.jobs.values()) >= 4:
                raise OutputError("Finish or cancel an existing export before starting another.", "BUSY")
            for identifier in list(self.jobs):
                if len(self.jobs) <= 32:
                    break
                if self.jobs[identifier]["state"] in TERMINAL:
                    del self.jobs[identifier]
            identifier = uuid.uuid4().hex
            info = target.stat()
            stage = Path(tempfile.mkdtemp(prefix=".output-", dir=self.library_root))
            (stage / "owner.json").write_text(json.dumps({"pid": os.getpid(), "purpose": "makeproject-output-snapshot-v1"}))
            job = {"jobId": identifier, "state": "rendering", "progress": {"completed": 0, "total": 0},
                   "conflicts": [], "destination": str(target), "destination_identity": (info.st_dev, info.st_ino),
                   "cancelled": threading.Event(), "stage": stage, "lastAccess": time.monotonic()}
            self.jobs[identifier] = job
            thread = threading.Thread(target=self._prepare, args=(job, payload, raw), daemon=True, name="makeproject-output")
            job["thread"] = thread
            thread.start()
            return self._status(job)

    def status(self, identifier):
        with self.lock:
            self._expire()
            job = self._get(identifier)
            job["lastAccess"] = time.monotonic()
            return self._status(job)

    @contextlib.contextmanager
    def _root_fd(self, job):
        target = Path(job["destination"])
        if target.resolve() != target:
            raise OutputError("The destination moved or became a symbolic link. Start the export again.", "DESTINATION_CHANGED")
        descriptor = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(descriptor)
            if (info.st_dev, info.st_ino) != job["destination_identity"]:
                raise OutputError("The destination was replaced. Start the export again.", "DESTINATION_CHANGED")
            yield descriptor
        finally:
            os.close(descriptor)

    def _finish(self, job, state, error=None, files=None):
        if job["stage"]:
            shutil.rmtree(job["stage"], ignore_errors=True)
        with self.lock:
            job["state"] = state
            job.pop("entries", None)
            job.pop("plans", None)
            if error is not None:
                job["error"] = error_record(error)
            if files is not None:
                job["files"] = files

    def _prepare(self, job, request, raw):
        try:
            if raw:
                entries = exported_entries(request.get("workspace"), request.get("collection"), request.get("path"))
            else:
                snapshot = request.get("request")
                if "fileTemplate" in request:
                    if not isinstance(snapshot, dict) or request.get("selectedPath") is not None:
                        raise OutputError("Choose either a generated selection or a standalone file template.")
                    snapshot = {**snapshot, "fileTemplate": request["fileTemplate"]}
                entries = generated_entries(render(snapshot, job["cancelled"], self.library_root), request.get("selectedPath"))
            check_cancelled(job["cancelled"])
            validate_entries(entries)
            self._guard_paths(job, (entry["path"] for entry in entries))
            stage = job["stage"]
            for index, entry in enumerate(entries):
                check_cancelled(job["cancelled"])
                if entry["kind"] == "file":
                    prepared = stage / str(index)
                    if "asset" in entry:
                        AssetStore(self.library_root).copy(entry.pop("asset"), prepared, check=lambda: check_cancelled(job["cancelled"]))
                    else:
                        prepared.write_bytes(entry.pop("data"))
                    entry["prepared"] = prepared
            with self._root_fd(job) as descriptor:
                plans = inspect_entries(descriptor, entries)
            self._guard_paths(job, (plan["actual"] for plan in plans))
            with self.lock:
                check_cancelled(job["cancelled"])
                job["entries"] = entries
                job["plans"] = plans
                job["conflicts"] = conflicts_for(entries, plans)
                job["progress"]["total"] = sum(entry["kind"] == "file" for entry in entries)
                job["state"] = "review"
        except Cancelled:
            self._finish(job, "cancelled")
        except Exception as error:
            self._finish(job, "error", error)

    def commit(self, identifier, choices):
        with self.lock:
            self._expire()
            job = self._get(identifier)
            if job["state"] != "review":
                raise OutputError("This export is not ready to write.", "INVALID_STATE")
            if not isinstance(choices, dict) or any(not isinstance(key, str) or value not in ("overwrite", "skip", "keep-both") for key, value in choices.items()):
                raise OutputError("Choose an action for every existing output file.")
            conflicts = {conflict["path"]: conflict for conflict in job["conflicts"]}
            if set(choices) != set(conflicts):
                raise OutputError("Choose an action for every existing output file.")
            if any(choice == "overwrite" and not conflicts[path]["canOverwrite"] for path, choice in choices.items()):
                raise OutputError("Folders cannot be overwritten. Keep both or skip this item.", "UNSAFE_PATH")
            skipped = {path for path, choice in choices.items() if choice == "skip"}
            job["progress"]["total"] = sum(entry["kind"] == "file" and not any(
                entry["path"] == path or entry["path"].startswith(path + "/") for path in skipped)
                for entry in job["entries"])
            job["state"] = "writing"
            thread = threading.Thread(target=self._publish, args=(job, dict(choices)), daemon=True, name="makeproject-publish")
            job["thread"] = thread
            thread.start()
            return self._status(job)

    def cancel(self, identifier):
        with self.lock:
            job = self._get(identifier)
            if job["state"] not in TERMINAL:
                job["cancelled"].set()
                if job["state"] == "review":
                    self._finish(job, "cancelled")
            return self._status(job)

    def _publish(self, job, choices):
        transaction = None
        transaction_identity = None
        records = []
        identities = {}
        retain = False
        finished_state = "error"
        finished_error = None
        files = None
        try:
            check_cancelled(job["cancelled"])
            with self._root_fd(job) as root_fd:
                # Revalidate all paths before creating anything. Directories use
                # inode identity so unrelated additions do not invalidate a plan.
                if inspect_entries(root_fd, job["entries"]) != job["plans"]:
                    raise OutputError("The destination changed since review. Start the export again; no files were written.", "DESTINATION_CHANGED")
                name = ".makeproject-output-" + uuid.uuid4().hex
                os.mkdir(name, mode=0o700, dir_fd=root_fd)
                transaction = Path(job["destination"]) / name
                with directory_fd(root_fd, name) as transaction_fd:
                    info = os.fstat(transaction_fd)
                    transaction_identity = ("folder", info.st_dev, info.st_ino)
                    record_recovery(transaction_fd, {"jobId": job["jobId"], "destination": job["destination"],
                                                     "purpose": "Originals retained here belong to the listed output paths."})
                    files = self._write_entries(job, choices, root_fd, transaction_fd, records, identities)
            finished_state = "complete"
        except BaseException as error:
            if transaction is not None:
                try:
                    with self._root_fd(job) as root_fd, directory_fd(root_fd, transaction.name) as transaction_fd:
                        retain = self._rollback(root_fd, transaction_fd, records, identities)
                except Exception:
                    retain = True
            if retain:
                message = f"{str(error) or 'Export cancelled.'} Some files changed during export. Original files are preserved in {transaction}."
                finished_error = OutputError(message, "RECOVERY_REQUIRED")
            elif isinstance(error, Cancelled):
                finished_state = "cancelled"
            else:
                finished_error = error
        finally:
            if transaction is not None and not retain:
                try:
                    with self._root_fd(job) as root_fd:
                        if fingerprint_at(root_fd, transaction.name) != transaction_identity:
                            raise OutputError("The output transaction folder changed.", "DESTINATION_CHANGED")
                        shutil.rmtree(transaction.name, dir_fd=root_fd)
                except Exception:
                    finished_state = "error"
                    finished_error = OutputError(f"The destination changed during cleanup. Recovery files were retained in {transaction}.", "RECOVERY_REQUIRED")
            self._finish(job, finished_state, error=finished_error, files=files if finished_state == "complete" else None)

    def _write_entries(self, job, choices, root_fd, transaction_fd, records, identities):
        destinations = {"": ""}
        files = []
        # Reserve all incoming names too: a keep-both name must not steal a
        # later output file's intended path on a case-sensitive filesystem.
        reserved = {folded(entry["path"]) for entry in job["entries"]}
        for index, (entry, plan) in enumerate(zip(job["entries"], job["plans"])):
            check_cancelled(job["cancelled"])
            relative = PurePosixPath(entry["path"])
            parent_key = str(relative.parent) if str(relative.parent) != "." else ""
            parent = destinations.get(parent_key)
            if parent is None or choices.get(entry["path"]) == "skip":
                destinations[entry["path"]] = None
                continue
            with directory_fd(root_fd, parent, identities) as parent_fd:
                desired = relative.name
                actual = matching_name(parent_fd, desired)
                before = fingerprint_at(parent_fd, actual)
                choice = choices.get(entry["path"])
                if choice == "keep-both":
                    stem, suffix = (desired, "") if entry["kind"] == "folder" else (PurePosixPath(desired).stem, PurePosixPath(desired).suffix)
                    number = 2
                    while True:
                        candidate = f"{stem} ({number}){suffix}"
                        candidate_path = str(PurePosixPath(parent) / candidate)
                        if folded(candidate_path) not in reserved and fingerprint_at(parent_fd, matching_name(parent_fd, candidate)) is None:
                            actual, before = candidate, None
                            reserved.add(folded(candidate_path))
                            break
                        number += 1
                output_path = str(PurePosixPath(parent) / actual)
                self._guard_paths(job, [output_path])
                destinations[entry["path"]] = output_path
                # A parent renamed for keep-both makes all its children new.
                expected = plan["fingerprint"] if output_path == plan["actual"] else None
                if before != expected:
                    raise OutputError(f'Output changed during export: "{output_path}".', "DESTINATION_CHANGED")
                if entry["kind"] == "folder":
                    if before is None:
                        os.mkdir(actual, dir_fd=parent_fd)
                        before = fingerprint_at(parent_fd, actual)
                        records.append({"path": output_path, "kind": "folder", "published": before})
                    identities[output_path] = before
                    continue
                stage_name = f"new-{index}"
                descriptor = os.open(stage_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=transaction_fd)
                with os.fdopen(descriptor, "wb") as output, entry["prepared"].open("rb") as source:
                    while chunk := source.read(1024 * 1024):
                        check_cancelled(job["cancelled"])
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                    os.fchmod(output.fileno(), before[5] if before else 0o644)
                record = {"path": output_path, "kind": "file", "published": None}
                if before is not None:
                    if choice != "overwrite":
                        raise OutputError(f'Output already exists: "{output_path}".', "FILE_EXISTS")
                    backup = f"original-{index}"
                    record_recovery(transaction_fd, {"path": output_path, "original": backup})
                    os.rename(actual, backup, src_dir_fd=parent_fd, dst_dir_fd=transaction_fd)
                    record["backup"] = backup
                    records.append(record)
                    if fingerprint_at(transaction_fd, backup) != before:
                        raise OutputError(f'Output changed during export: "{output_path}".', "DESTINATION_CHANGED")
                else:
                    records.append(record)
                expected_publication = fingerprint_at(transaction_fd, stage_name)
                # Exclusive link protects against an arrival after preflight or
                # after moving an approved original into the rollback directory.
                os.link(stage_name, actual, src_dir_fd=transaction_fd, dst_dir_fd=parent_fd, follow_symlinks=False)
                record["published"] = expected_publication
                if fingerprint_at(parent_fd, actual) != expected_publication:
                    raise OutputError(f'Output changed during export: "{output_path}".', "DESTINATION_CHANGED")
                files.append(output_path)
                with self.lock:
                    job["progress"]["completed"] += 1
        check_cancelled(job["cancelled"])
        return files

    def _rollback(self, root_fd, transaction_fd, records, identities):
        retain = False
        for record in reversed(records):
            relative = PurePosixPath(record["path"])
            parent = str(relative.parent) if str(relative.parent) != "." else ""
            try:
                with directory_fd(root_fd, parent, identities) as parent_fd:
                    current = fingerprint_at(parent_fd, relative.name)
                    if record["kind"] == "folder":
                        if current == record["published"]:
                            # Nonempty means another writer added something;
                            # leave that directory and its contents intact.
                            with contextlib.suppress(OSError):
                                os.rmdir(relative.name, dir_fd=parent_fd)
                        continue
                    if current is not None:
                        if current != record["published"]:
                            retain = retain or "backup" in record
                            continue
                        # Move first, then validate the moved object. If another
                        # writer replaced the destination between inspection and
                        # rename, preserve/restore that object instead of deleting
                        # it based on the stale fingerprint.
                        rollback_name = "rollback-" + uuid.uuid4().hex
                        record_recovery(transaction_fd, {"path": record["path"], "rollbackCandidate": rollback_name})
                        os.rename(relative.name, rollback_name, src_dir_fd=parent_fd, dst_dir_fd=transaction_fd)
                        try:
                            moved = fingerprint_at(transaction_fd, rollback_name)
                        except (OSError, OutputError):
                            moved = None
                        if moved != record["published"]:
                            try:
                                os.link(rollback_name, relative.name, src_dir_fd=transaction_fd,
                                        dst_dir_fd=parent_fd, follow_symlinks=False)
                                os.unlink(rollback_name, dir_fd=transaction_fd)
                            except Exception:
                                retain = True
                            retain = retain or "backup" in record
                            continue
                        os.unlink(rollback_name, dir_fd=transaction_fd)
                    if "backup" in record:
                        # Exclusive restoration also preserves a newly arrived
                        # external file instead of replacing it during rollback.
                        os.link(record["backup"], relative.name, src_dir_fd=transaction_fd,
                                dst_dir_fd=parent_fd, follow_symlinks=False)
            except Exception:
                retain = retain or "backup" in record
        return retain

    def close(self):
        with self.lock:
            self.closed = True
            jobs = list(self.jobs.values())
            for job in jobs:
                job["cancelled"].set()
                if job["state"] == "review":
                    self._finish(job, "cancelled")
        for job in jobs:
            job["thread"].join()
