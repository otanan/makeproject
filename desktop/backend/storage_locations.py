"""Whole-library location changes with a stable bootstrap and reversible activation.

The bootstrap owns routing only. A library owns templates, settings, drafts and
backups. Destination data is prepared and validated before the routing pointer
changes; an interrupted preparation rolls back without deleting the old library.
"""
import contextlib
from copy import deepcopy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import unicodedata
import uuid

import yaml
from assets import AssetStore
from engine_adapter import validate_workspace, validate_settings, validate_path

MARKER = '.makeproject-library.json'
ROUTE = 'library-location.json'
JOURNAL = '.location-change.json'
MUTATIONS = {'save', 'session', 'manage', 'import_production', 'configure_location', 'migrate_legacy',
             'generate', 'generation_start', 'export_start', 'output_commit', 'prepare_update', 'resume_update',
             'asset_upload_start', 'asset_upload_chunk', 'asset_upload_finish', 'asset_upload_cancel', 'media_preview'}


class LocationError(ValueError):
    def __init__(self, message, code='INVALID_LOCATION'):
        super().__init__(message)
        self.code = code


def valid_token(value):
    return isinstance(value, str) and len(value) == 32 and all(char in '0123456789abcdef' for char in value)


def folded(value):
    return unicodedata.normalize('NFC', str(value)).casefold()


def overlaps(a, b):
    a, b = folded(a).rstrip('/'), folded(b).rstrip('/')
    return a == b or a.startswith(b + '/') or b.startswith(a + '/')


def write_json(path, value):
    from service import atomic_write, encoded_json
    atomic_write(path, encoded_json(value))
    sync_directory(path.parent)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def sync_tree(root):
    from service import walk_files
    directories = [root]
    for path in walk_files(root):
        if path.is_dir():
            directories.append(path)
        else:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    for directory in reversed(directories):
        sync_directory(directory)


def read_json(path, default=None):
    from service import read_json as read
    return read(path, default)


def fingerprint(path):
    """Identity plus contents/modes: never adopt a foreign replacement as ours."""
    from service import walk_files
    if not path.exists() and not path.is_symlink():
        return None
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise LocationError(f'Library storage cannot contain symbolic links or special files: {path}.', 'UNSAFE_PATH')
    digest = hashlib.sha256()
    paths = [path, *sorted(walk_files(path), key=lambda item: item.as_posix())] if path.is_dir() else [path]
    for item in paths:
        before = item.lstat()
        digest.update(str(item.relative_to(path)).encode())
        digest.update(str(stat.S_IMODE(before.st_mode)).encode())
        if item.is_file():
            digest.update(b'F')
            digest.update(item.read_bytes())
        else:
            digest.update(b'D')
        after = item.lstat()
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            raise LocationError('The library changed while it was being copied. Try again.', 'CONFLICT')
    return ['directory' if path.is_dir() else 'file', info.st_dev, info.st_ino, digest.hexdigest()]


def copy_entry(source, destination):
    if source.is_dir():
        shutil.copytree(source, destination, symlinks=True, copy_function=shutil.copy2)
    else:
        shutil.copy2(source, destination, follow_symlinks=False)
    copied = fingerprint(destination)
    original = fingerprint(source)
    if copied[0] != original[0] or copied[3] != original[3]:
        raise LocationError("The library copy did not match its source. Nothing was activated.", "COPY_FAILED")


def remove_entry(path):
    if path.is_symlink():
        raise LocationError('A pending library path became a symbolic link.', 'UNSAFE_PATH')
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


class LibraryLocations:
    def __init__(self, service):
        self.service = service
        self.bootstrap = service.bootstrap_root
        self.config = self.bootstrap / ROUTE
        self.journal = self.bootstrap / JOURNAL
        self.lock = self.bootstrap / '.routing.lock'
        self.route = {'version': 1, 'root': str(self.bootstrap), 'token': ''}

    @contextlib.contextmanager
    def routing_lock(self):
        if self.lock.is_symlink():
            raise LocationError('The library routing lock cannot be a symbolic link.', 'UNSAFE_PATH')
        with self.lock.open('a+b') as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                self.recover()
                self.route = self._read_route()
                self.service._set_active_root(Path(self.route['root']))
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    def _read_route(self):
        data = read_json(self.config)
        if data is None:
            return {'version': 1, 'root': str(self.bootstrap), 'token': ''}
        if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('root'), str) or not valid_token(data.get('token')):
            raise LocationError('The library location setting is invalid. Its data has been preserved.', 'INVALID_DATA')
        path = Path(data['root'])
        if not path.is_absolute() or '\0' in str(path):
            raise LocationError('The configured library path is invalid.', 'UNSAFE_PATH')
        canonical = self._validate_destination(path, allow_missing=True, strict_preferences=False)
        if str(canonical) != data["root"]:
            raise LocationError("The configured library path changed or became a symbolic link.", "UNSAFE_PATH")
        return data

    def available(self):
        root = self.service.root
        return root.is_dir() and not root.is_symlink() and (root / 'library').is_dir() and not (root / 'library').is_symlink()

    def info(self):
        root = Path(self.route['root'])
        return {'root': str(root), 'defaultRoot': str(self.bootstrap),
                'configured': '' if folded(root) == folded(self.bootstrap) else str(root),
                'token': self.route['token'], 'available': self.available()}

    def check_request(self, request):
        if request.get('action') in MUTATIONS and request.get('expectedLocation', '') != self.route['token']:
            raise LocationError('The active library location changed. Reload the library before saving; your open edits are preserved.', 'LOCATION_CHANGED')

    def _protected_roots(self, strict=True):
        production = self.service.production_root
        paths = [production, production / 'project_templates', production / 'file_templates', production / 'custom_tokens.yaml']
        # A production destination must never adopt or replace Lab's working
        # library. Its routing pointer is read only to protect a moved library.
        lab = self.service.lab_root
        paths.append(lab)
        try:
            route = read_json(lab / ROUTE)
            if isinstance(route, dict) and isinstance(route.get('root'), str):
                candidate = Path(route['root']).expanduser()
                if candidate.is_absolute() and '\0' not in str(candidate):
                    paths.append(candidate)
        except (ValueError, OSError):
            # The migration review reports damaged Lab routing. An unrelated
            # PyQt source or an explicit fresh start must remain available.
            pass
        preferences = production / 'preferences.yaml'
        try:
            if preferences.is_symlink():
                raise LocationError('The MakeProject preferences are a symbolic link.', 'UNSAFE_PATH')
            if preferences.exists():
                data = yaml.safe_load(preferences.read_text()) or {}
                if not isinstance(data, dict):
                    raise LocationError('The MakeProject location preferences cannot be read safely.', 'INVALID_DATA')
                for key in ('project_templates_dir', 'file_templates_dir', 'custom_tokens_path'):
                    value = data.get(key)
                    if isinstance(value, str) and value:
                        paths.append(Path(value).expanduser().resolve())
        except (ValueError, OSError, yaml.YAMLError):
            if strict:
                raise LocationError('MakeProject location preferences cannot be read safely. Repair them before choosing a new library folder.', 'INVALID_DATA')
        return [path.resolve() for path in paths]

    def _validate_destination(self, path, allow_missing=False, allow_active=False, strict_preferences=True):
        if not path.is_absolute() or '\0' in str(path):
            raise LocationError('Choose an absolute library folder.')
        if path.is_symlink():
            raise LocationError('The library folder cannot be a symbolic link.', 'UNSAFE_PATH')
        canonical = path.resolve()
        # /tmp and /var are macOS system aliases; user-created path aliases are
        # normalized, then containment and identity are checked on real paths.
        for protected in self._protected_roots(strict=strict_preferences):
            if overlaps(canonical, protected):
                raise LocationError('Choose a location separate from the working MakeProject library and its configured template folders.', 'UNSAFE_PATH')
        if overlaps(canonical, self.bootstrap) and folded(canonical) != folded(self.bootstrap):
            raise LocationError('The new library must be outside the application-support folder.', 'UNSAFE_PATH')
        active = self.service.root.resolve()
        for reserved in (active, self.bootstrap):
            if (folded(canonical) == folded(reserved) and canonical != reserved
                    and not (canonical.exists() and reserved.exists() and os.path.samefile(canonical, reserved))):
                raise LocationError('Choose a distinct library folder; this path aliases an existing location.', 'UNSAFE_PATH')
        if overlaps(canonical, active) and folded(canonical) != folded(active) and folded(canonical) != folded(self.bootstrap):
            raise LocationError('The new library cannot contain or be inside the current library.', 'UNSAFE_PATH')
        if canonical.exists() and not canonical.is_dir():
            raise LocationError('The library location must be a folder.')
        if not allow_missing and not canonical.exists():
            raise LocationError('That library folder is unavailable. It was not recreated.', 'LOCATION_UNAVAILABLE')
        return canonical

    def _valid_library(self, root):
        from service import read_workspace, walk_files, DEFAULT_SETTINGS
        if root.is_symlink() or not root.is_dir():
            raise LocationError('Choose an existing MakeProject library folder.', 'LOCATION_UNAVAILABLE')
        current = root / 'library'
        for path in (current, current / 'projects', current / 'files'):
            if path.is_symlink() or not path.is_dir():
                raise LocationError('That folder is not a complete MakeProject library.', 'INVALID_DATA')
        for filename in ('settings.json', 'metadata.json'):
            if not (current / filename).is_file() or (current / filename).is_symlink():
                raise LocationError('That folder is not a complete MakeProject library.', 'INVALID_DATA')
        if (root / '.transaction.json').exists():
            raise LocationError('That library has an unfinished save. Open it at its original location to finish recovery first.', 'RECOVERY_REQUIRED')
        asset_store = self.service.assets if root == self.service.root else AssetStore(root)
        workspace, _ = read_workspace(current / 'projects', current / 'files', asset_store)
        settings = validate_settings(read_json(current / 'settings.json', DEFAULT_SETTINGS))
        metadata = read_json(current / 'metadata.json', {})
        if not isinstance(metadata, dict):
            raise LocationError('The library metadata is invalid.', 'INVALID_DATA')
        marker = read_json(root / MARKER)
        if marker is not None and (not isinstance(marker, dict) or marker.get('format') != 'makeproject-lab-library' or marker.get('version') != 1):
            raise LocationError('The library marker is invalid.', 'INVALID_DATA')
        # Validate paths here; full streamed fingerprints belong to copy/recovery,
        # not every load of a multi-gigabyte binary library.
        for _ in walk_files(current):
            pass
        if (root / 'backups').exists():
            for _ in walk_files(root / 'backups'):
                pass
        session = self.service._normalize_session(read_json(root / 'session.json'), asset_store)
        return workspace, settings, session

    def _validate_session(self, value, required=True):
        if not isinstance(value, dict) or value.get('version') != 1 or not isinstance(value.get('state'), dict) or not isinstance(value.get('baseRevision'), str):
            if not required:
                return None
            raise LocationError('The current recovery draft is missing or invalid.', 'INVALID_DATA')
        validate_workspace(value['state'].get('workspace'))
        validate_settings(value['state'].get('settings'))
        return deepcopy(value)

    def _session_for_target(self, saved, old_session, source_session, old_revision, new_revision, operation, copying):
        workspace, settings = saved
        candidate = source_session if copying else old_session
        session = self._validate_session(candidate) if candidate is not None else None
        if session is None:
            preferences = deepcopy((source_session or {}).get('state', {}))
            preferences.update(workspace=workspace, settings=settings, project=next(iter(workspace['projects']), ''),
                               file=next(iter(workspace['files']), next(iter(workspace['binaryFiles']), '')),
                               title='', tokens={}, projectDetails={})
            session = {'version': 1, 'state': preferences, 'baseRevision': new_revision, 'dirty': False}
        elif session['baseRevision'] == old_revision or not session.get('dirty'):
            session['baseRevision'] = new_revision
        session['completedLocationId'] = operation
        return session

    def configure(self, request):
        service = self.service
        mode = request.get('mode')
        if mode not in ('copy', 'existing'):
            raise LocationError('Choose whether to copy this library or open an existing library.')
        operation = request.get('operationId')
        if not isinstance(operation, str) or not operation or len(operation) > 100:
            raise LocationError('A location change needs an operation identifier.')
        destination = request.get('destination')
        if not isinstance(destination, str) or not destination.strip():
            raise LocationError('Choose a library folder.')
        destination = self._validate_destination(Path(destination).expanduser(), allow_missing=mode == 'copy')
        old_snapshot = None
        try:
            if self.available():
                self._valid_library(service.root)
                old_snapshot = service._snapshot()
        except (ValueError, OSError):
            if request.get('session') is not None or request.get('expectedRevision') is not None:
                raise
        if old_snapshot is None:
            if mode != 'existing' or request.get('session') is not None or request.get('expectedRevision') is not None:
                raise LocationError('The current library is unavailable. Open another existing library; the old folder will be preserved.', 'LOCATION_UNAVAILABLE')
            session = None
        else:
            if request.get('expectedRevision') != old_snapshot['revision']:
                raise LocationError('The saved library changed. Reload before changing its location.', 'CONFLICT')
            session = self._validate_session(request.get('session'))
            if session['baseRevision'] != old_snapshot['revision']:
                raise LocationError('The draft belongs to an older library revision. Reload before changing locations.', 'CONFLICT')
            if mode == 'existing' and (session.get('dirty') or validate_workspace(session['state']['workspace']) != old_snapshot['workspace'] or validate_settings(session['state']['settings']) != old_snapshot['settings']):
                raise LocationError('Save your template and Python-setting edits before opening another library.', 'UNSAVED_CHANGES')
        if service.assets._uploads:
            raise LocationError('Finish or cancel binary imports before changing the library location.', 'BUSY')
        if ((service._output_jobs is not None and service._output_jobs.has_active_jobs())
                or self._has_live_output(source=service.root) or self._has_live_output(source=destination)):
            raise LocationError('Finish or cancel generation and exports before changing the library location.', 'BUSY')
        if folded(destination) == folded(service.root):
            if old_snapshot is None:
                raise LocationError('That library is still unavailable.', 'LOCATION_UNAVAILABLE')
            session['completedLocationId'] = operation
            write_json(service.session_path, session)
            return service._snapshot()
        if mode == 'copy':
            if destination.exists() and any(path.name not in {'.DS_Store', '.service.lock'} for path in destination.iterdir()):
                raise LocationError('Copying requires a new or empty folder. Choose Open existing library to use an existing library folder.', 'NOT_EMPTY')
            if not destination.parent.is_dir():
                raise LocationError('Create the parent folder first, then choose the new library location.')
            destination.mkdir(exist_ok=True)
        else:
            self._valid_library(destination)
        lock_path = destination / '.service.lock'
        if lock_path.is_symlink():
            raise LocationError('The destination lock is a symbolic link.', 'UNSAFE_PATH')
        with lock_path.open('a+b') as target_lock:
            try:
                fcntl.flock(target_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise LocationError('That library is busy in another app. Close it before switching.', 'BUSY') from error
            try:
                return self._configure_locked(destination, mode, operation, session, old_snapshot)
            finally:
                fcntl.flock(target_lock.fileno(), fcntl.LOCK_UN)

    def _has_live_output(self, source):
        for stage in source.glob('.output-*'):
            if stage.is_symlink() or not stage.is_dir():
                continue
            owner = read_json(stage / 'owner.json', {})
            if not isinstance(owner, dict) or owner.get('purpose') != 'makeproject-output-snapshot-v1':
                continue
            pid = owner.get('pid')
            if not isinstance(pid, int) or pid <= 0:
                continue
            try:
                os.kill(pid, 0)
                return True
            except ProcessLookupError:
                pass
            except PermissionError:
                return True
        return False

    def _configure_locked(self, destination, mode, operation, session, source_snapshot):
        service = self.service
        source = service.root
        if session is not None:
            # Protect keystrokes newer than the debounce before copying anything.
            write_json(service.session_path, session)
        nonce = uuid.uuid4().hex
        stage = destination / ('.location-' + nonce)
        stage.mkdir(mode=0o700)
        entries = []
        journal_written = False
        try:
            origin = source if mode == 'copy' else destination
            original = {name: fingerprint(origin / name) for name in ('library', 'session.json', MARKER)}
            workspace, settings, old_session = self._valid_library(origin)
            old_revision = service._revision(origin / 'library')
            source_hash = original['library']
            copy_entry(origin / 'library', stage / 'next-library')
            if fingerprint(origin / 'library') != source_hash:
                raise LocationError('The library changed during copying. Nothing was activated.', 'CONFLICT')
            metadata = read_json(stage / 'next-library/metadata.json', {})
            metadata['locationGeneration'] = nonce
            write_json(stage / 'next-library/metadata.json', metadata)
            new_revision = service._revision(stage / 'next-library')
            next_session = self._session_for_target((workspace, settings), old_session, session, old_revision,
                                                   new_revision, operation, mode == 'copy')
            write_json(stage / 'next-session.json', next_session)
            old_marker = read_json(origin / MARKER, {}) or {}
            marker = {'format': 'makeproject-lab-library', 'version': 1,
                      'id': uuid.uuid4().hex if mode == 'copy' else old_marker.get('id', uuid.uuid4().hex)}
            write_json(stage / ('next-' + MARKER), marker)
            names = ['library', 'session.json', MARKER]
            if mode == 'copy' and (source / 'assets').exists():
                before_assets = fingerprint(source / 'assets')
                copy_entry(source / 'assets', stage / 'next-assets')
                if fingerprint(source / 'assets') != before_assets or fingerprint(stage / 'next-assets')[3] != before_assets[3]:
                    raise LocationError('Binary assets changed during copying. Try again.', 'CONFLICT')
                names.append('assets')
            if mode == 'copy' and (source / 'backups').exists():
                before = fingerprint(source / 'backups')
                copy_entry(source / 'backups', stage / 'next-backups')
                if fingerprint(source / 'backups') != before:
                    raise LocationError('Library backups changed during copying. Try again.', 'CONFLICT')
                names.append('backups')
            if any(fingerprint(origin / name) != digest for name, digest in original.items()):
                raise LocationError('The library changed during preparation. Nothing was activated.', 'CONFLICT')
            for name in names:
                entries.append({'name': name, 'old': fingerprint(destination / name),
                                'new': fingerprint(stage / ('next-' + name))})
            if source_snapshot is not None and service._revision() != source_snapshot['revision']:
                raise LocationError('The source changed during preparation. Reload before switching libraries.', 'CONFLICT')
            if mode == 'copy' and any(entry['old'] is not None for entry in entries):
                raise LocationError('The destination is no longer empty. Nothing was activated.', 'CONFLICT')
            next_route = {'version': 1, 'root': str(destination), 'token': nonce}
            journal = {'version': 1, 'stage': str(stage), 'destination': str(destination),
                       'destinationIdentity': [destination.stat().st_dev, destination.stat().st_ino],
                       'entries': entries, 'previousRoute': self.route, 'nextRoute': next_route}
            sync_tree(stage)
            write_json(self.journal, journal)
            journal_written = True
            self._publish(journal)
            if self._read_route() != self.route:
                raise LocationError('The library location setting changed during preparation.', 'CONFLICT')
            # This is the commit point. Everything the new root needs exists.
            write_json(self.config, next_route)
            self._finish(journal)
            self.route = next_route
            service._set_active_root(destination)
            return service._snapshot()
        except BaseException:
            if journal_written:
                self.recover()
            elif stage.exists():
                shutil.rmtree(stage)
            raise

    def _validate_journal(self, journal):
        if not isinstance(journal, dict) or journal.get('version') != 1:
            raise LocationError('The pending library-location change is invalid.', 'INVALID_DATA')
        target = Path(journal.get('destination', ''))
        token = (journal.get('nextRoute') or {}).get('token')
        if not target.is_absolute() or not valid_token(token):
            raise LocationError('The pending library location is invalid.', 'INVALID_DATA')
        target = self._validate_destination(target, allow_active=True, strict_preferences=False)
        if journal['nextRoute'] != {'version': 1, 'root': str(target), 'token': token}:
            raise LocationError('The pending library routing target is invalid.', 'INVALID_DATA')
        previous = journal.get('previousRoute')
        if (not isinstance(previous, dict) or previous.get('version') != 1
                or not isinstance(previous.get('root'), str)
                or not Path(previous['root']).is_absolute()
                or (previous.get('token') != '' and not valid_token(previous.get('token')))):
            raise LocationError('The prior library routing setting is invalid.', 'INVALID_DATA')
        stage = Path(journal.get('stage', ''))
        if stage != target / ('.location-' + token) or stage.is_symlink() or not stage.is_dir():
            raise LocationError('The pending library staging folder is unavailable.', 'RECOVERY_REQUIRED')
        info = target.stat()
        if journal.get('destinationIdentity') != [info.st_dev, info.st_ino]:
            raise LocationError('The pending destination was replaced. Its recovery files have been preserved.', 'CONFLICT')
        entries = journal.get('entries')
        if not isinstance(entries, list) or not entries or len(entries) > 5:
            raise LocationError('The pending library entries are invalid.', 'INVALID_DATA')
        names = [entry.get('name') for entry in entries if isinstance(entry, dict)]
        if len(set(names)) != len(entries) or not set(names).issubset({'library', 'session.json', MARKER, 'backups', 'assets'}):
            raise LocationError('The pending library entries contain unsafe paths.', 'UNSAFE_PATH')
        for entry in entries:
            for key in ('old', 'new'):
                value = entry.get(key)
                if value is None and key == 'old':
                    continue
                if (not isinstance(value, list) or len(value) != 4
                        or value[0] not in ('file', 'directory')
                        or not isinstance(value[1], int) or not isinstance(value[2], int)
                        or not isinstance(value[3], str) or len(value[3]) != 64):
                    raise LocationError('A pending library fingerprint is invalid.', 'INVALID_DATA')
            for prefix in ('next-', 'old-'):
                if (stage / (prefix + entry['name'])).is_symlink():
                    raise LocationError('A pending library entry became a symbolic link.', 'UNSAFE_PATH')
        return target, stage, entries

    def _publish(self, journal):
        target, stage, entries = self._validate_journal(journal)
        for entry in entries:
            name = entry['name']
            current, incoming, backup = target / name, stage / ('next-' + name), stage / ('old-' + name)
            if fingerprint(current) != entry['old'] or fingerprint(incoming) != entry['new']:
                raise LocationError('The destination changed during preparation. Nothing will be overwritten.', 'CONFLICT')
            if current.exists():
                os.replace(current, backup)
            os.replace(incoming, current)
            if fingerprint(current) != entry['new']:
                raise LocationError('The library changed during publication. All copies have been preserved.', 'CONFLICT')
            sync_directory(target)
            sync_directory(stage)

    def _finish(self, journal):
        target, stage, entries = self._validate_journal(journal)
        for entry in entries:
            if fingerprint(target / entry['name']) != entry['new']:
                raise LocationError('The active library changed during location recovery. Its data has been preserved.', 'CONFLICT')
        # Retain the previous destination draft; the source library is untouched.
        prior = stage / 'old-session.json'
        if prior.exists():
            backups = target / 'backups'
            if backups.is_symlink():
                raise LocationError('The backup folder became a symbolic link.', 'UNSAFE_PATH')
            backups.mkdir(exist_ok=True)
            archive = backups / ('location-' + journal['nextRoute']['token'] + '-session.json')
            if not archive.exists():
                # Atomic, flushed archive survives a crash before journal cleanup.
                from service import atomic_write
                atomic_write(archive, prior.read_bytes())
                sync_directory(backups)
        # Remove the decision before its staging; interrupted cleanup is harmless.
        self.journal.unlink()
        sync_directory(self.bootstrap)
        shutil.rmtree(stage)

    def recover(self):
        journal = read_json(self.journal)
        if journal is None:
            return
        target, stage, entries = self._validate_journal(journal)
        current_route = self._read_route()
        if current_route == journal.get('nextRoute'):
            self._finish(journal)
            return
        if current_route != journal.get('previousRoute'):
            raise LocationError('The library routing setting changed during recovery. All copies have been preserved.', 'CONFLICT')
        for entry in reversed(entries):
            name = entry['name']
            current, incoming, backup = target / name, stage / ('next-' + name), stage / ('old-' + name)
            actual = fingerprint(current)
            if actual == entry['new']:
                if incoming.exists():
                    raise LocationError('The pending library has conflicting copies. Its data has been preserved.', 'CONFLICT')
                os.replace(current, incoming)
                actual = None
            if backup.exists():
                if fingerprint(backup) != entry['old'] or actual is not None:
                    raise LocationError('The destination changed during rollback. All copies have been preserved.', 'CONFLICT')
                os.replace(backup, current)
                sync_directory(target)
                sync_directory(stage)
            elif actual != entry['old']:
                raise LocationError('The destination changed during rollback. All copies have been preserved.', 'CONFLICT')
        sync_directory(target)
        sync_directory(stage)
        self.journal.unlink()
        sync_directory(self.bootstrap)
        shutil.rmtree(stage)

    def resolve(self, request):
        collection = request.get('collection')
        if collection == 'root':
            if not self.available():
                raise LocationError('The active library is unavailable.', 'LOCATION_UNAVAILABLE')
            return {'path': str(self.service.root)}
        if collection not in ('projects', 'files'):
            raise LocationError('Choose a project or file-template library item.')
        relative = request.get('path') or ''
        if relative:
            validate_path(relative)
        base = self.service.current / collection
        target = base / relative
        if not target.exists():
            raise LocationError('That saved library item is unavailable.', 'NOT_FOUND')
        current = base
        for part in Path(relative).parts:
            current /= part
            if current.is_symlink():
                raise LocationError('Finder cannot follow a symbolic link in the library.', 'UNSAFE_PATH')
        if base.is_symlink() or not target.resolve().is_relative_to(base.resolve()):
            raise LocationError('That library path is unsafe.', 'UNSAFE_PATH')
        return {'path': str(target.resolve())}
