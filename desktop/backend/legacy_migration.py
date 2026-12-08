"""Reviewed, copy-only first-run migration from PyQt or the accepted Lab.

Sources are never opened as writable services. Everything is prepared beneath a
private stage; the new library is published last, with a replayable journal.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import uuid

import yaml

from engine_adapter import validate_path, validate_settings, validate_workspace

IGNORED = {'.DS_Store', '.localized', 'Thumbs.db', 'desktop.ini', '.git', '.hg', '.svn'}
ENTRIES = ('assets', 'backups', 'session.json', '.makeproject-library.json', 'migration.json', 'library')
JOURNAL = '.migration.json'
LIMIT = 16 * 1024 * 1024


def failure(message, code='MIGRATION_INVALID'):
    from service import ServiceError
    return ServiceError(message, code)


def present(path):
    return path.exists() or path.is_symlink()


def read_document(path, yaml_format=False, optional=False):
    if not present(path) and optional:
        return {}
    if path.is_symlink() or not path.is_file():
        raise failure(f'The source file is unavailable or is a symbolic link: {path}. Locate the original file and retry.')
    if path.stat().st_size > LIMIT:
        raise failure(f'The source settings file exceeds 16 MiB: {path}.')
    try:
        value = yaml.safe_load(path.read_text(encoding='utf-8')) if yaml_format else json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise failure(f'Cannot read {path}: {error}. Repair the source and retry.') from error
    return {} if value is None else value


def entries(root, ignore=IGNORED):
    if not present(root):
        return
    if root.is_symlink() or not root.is_dir():
        raise failure(f'Expected a real source folder: {root}. Symbolic links are not followed.')
    for current, folders, files in os.walk(root, followlinks=False):
        folders[:] = sorted(name for name in folders if name not in ignore)
        for name in folders + sorted(files):
            if name in ignore:
                continue
            path = Path(current) / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise failure(f'Cannot copy symbolic links or special files: {path}. Replace the link with a regular copy and retry.')
            yield path


def manifest(root, ignore=IGNORED):
    """Stream file hashes, rejecting source changes while each file is read."""
    if not present(root):
        return None
    before = root.lstat()
    if stat.S_ISLNK(before.st_mode) or not (stat.S_ISDIR(before.st_mode) or stat.S_ISREG(before.st_mode)):
        raise failure(f'Cannot copy symbolic links or special files: {root}.')
    result = {}
    paths = [root, *entries(root, ignore)] if root.is_dir() else [root]
    for path in paths:
        info = path.lstat()
        item = {'mode': stat.S_IMODE(info.st_mode), 'kind': 'directory' if path.is_dir() else 'file'}
        if item['kind'] == 'file':
            digest = hashlib.sha256()
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            item.update(size=info.st_size, sha256=digest.hexdigest())
        after = path.lstat()
        if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise failure('The source library changed during review. Save and close the source app, then retry.', 'CONFLICT')
        result[str(path.relative_to(root))] = item
    return result


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def copy_checked(source, destination, ignore=IGNORED):
    before = manifest(source, ignore)
    if before is None:
        return
    if source.is_dir():
        shutil.copytree(source, destination, symlinks=True,
                        ignore=lambda _path, names: [name for name in names if name in ignore])
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination, follow_symlinks=False)
    if manifest(source, ignore) != before or manifest(destination, ignore) != before:
        raise failure('The copied source did not match its reviewed contents. Nothing was activated.', 'CONFLICT')


class Migration:
    def __init__(self, service):
        self.service = service

    def _separate(self, path):
        from storage_locations import overlaps
        if overlaps(path.resolve(), self.service.root.resolve()):
            raise failure(f'The source overlaps the new library: {path}. Choose a separate source.')

    def _pyqt(self):
        source = self.service.production_root
        paths = {'preferences': source / 'preferences.yaml', 'legacyFiles': source / 'file_templates.yaml'}
        prefs = read_document(paths['preferences'], yaml_format=True, optional=True)
        if not isinstance(prefs, dict):
            raise failure(f'The preferences must contain a mapping: {paths["preferences"]}.')
        for name, key, default in (
            ('projects', 'project_templates_dir', source / 'project_templates'),
            ('files', 'file_templates_dir', source / 'file_templates'),
            ('tokens', 'custom_tokens_path', source / 'custom_tokens.yaml'),
        ):
            value = prefs.get(key)
            configured = isinstance(value, str) and bool(value.strip())
            path = Path(value).expanduser() if configured else default
            if not path.is_absolute() or '\0' in str(path):
                raise failure(f'The configured {key} must be an absolute path. Repair {paths["preferences"]} and retry.')
            if configured and not present(path):
                raise failure(f'The configured source is unavailable: {path}. Reconnect its drive or restore the folder/file, then retry.')
            if present(path) and (path.is_symlink() or (not path.is_file() if name == 'tokens' else not path.is_dir())):
                raise failure(f'The configured source has the wrong type or is a symbolic link: {path}.')
            self._separate(path)
            paths[name] = path
        self._separate(source)
        tokens = read_document(paths['tokens'], yaml_format=True, optional=True)
        if not isinstance(tokens, dict):
            raise failure(f'The custom tokens must contain a mapping: {paths["tokens"]}.')
        projects = [p for p in entries(paths['projects']) if p.is_file()]
        files = [p for p in entries(paths['files']) if p.is_file()]
        for path in projects:
            if path.suffix not in ('.yaml', '.yml'):
                raise failure(f'Unexpected file in the project templates folder: {path}. Move this non-project file elsewhere and retry.')
            if path.stat().st_size > 12 * 1024 * 1024:
                raise failure(f'The project template exceeds the 12 MiB editor limit: {path}.', 'TOO_LARGE')
        old_files = self._old_files(paths['legacyFiles']) if not files and present(paths['legacyFiles']) else {}
        warnings = []
        if files and present(paths['legacyFiles']):
            warnings.append('The active file templates folder will be used. The older file_templates.yaml archive is preserved in the migration backup.')
        interpreter = prefs.get('python_interpreter_path', '')
        if isinstance(interpreter, str) and interpreter:
            if self._bundled_interpreter(interpreter):
                warnings.append('The old bundled Python setting will use the new bundled Python runtime.')
            elif not Path(interpreter).expanduser().is_file():
                warnings.append('The custom Python interpreter is unavailable. Its path will be preserved; select an interpreter in Settings before running Python templates.')
        destination = prefs.get('project_generation_dir')
        if isinstance(destination, str) and destination.strip() and '\0' not in destination:
            output = Path(destination).expanduser()
            if output.is_absolute() and not output.is_dir():
                warnings.append('The project output folder is unavailable. Its path will be preserved; reconnect its drive or choose a folder before generating.')
        return paths, prefs, tokens, old_files, {'projects': len(projects), 'files': len(files) or len(old_files), 'tokens': len(tokens)}, warnings

    @staticmethod
    def _old_files(path):
        data = read_document(path, yaml_format=True)
        result = {}
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict) or not isinstance(item.get('name'), str) or item['name'] in result:
                    raise failure(f'Invalid or duplicate template entry in {path}.')
                result[item['name']] = item.get('content', '')
        elif isinstance(data, dict):
            result = data
        else:
            raise failure(f'The legacy template file must contain a mapping or list: {path}.')
        for name, value in result.items():
            validate_path(name)
            if not isinstance(value, (str, bytes)):
                raise failure(f'Template {name} in {path} must contain text or bytes.')
        return result

    @staticmethod
    def _bundled_interpreter(value):
        path = str(Path(value).expanduser()).replace('\\', '/')
        return any(f'/{name}.app/Contents/MacOS/' in path for name in ('MakeProject', 'MakeProject Lab'))

    def _lab(self):
        bootstrap = self.service.lab_root
        route_path = bootstrap / 'library-location.json'
        route = read_document(route_path, optional=True)
        source = bootstrap
        if route:
            from storage_locations import valid_token
            if not isinstance(route, dict) or route.get('version') != 1 or not isinstance(route.get('root'), str) or not valid_token(route.get('token')):
                raise failure(f'The Lab library location is invalid: {route_path}. Open Lab and repair its location before migrating.')
            source = Path(route['root']).expanduser()
            if not source.is_absolute() or '\0' in str(source):
                raise failure('The Lab library location must be an absolute path.')
        self._separate(source)
        if source.is_symlink() or not source.is_dir():
            raise failure(f'The Lab library folder is unavailable: {source}. Reconnect its drive or repair the location in Lab, then retry.')
        for journal in (source / '.transaction.json', bootstrap / '.location-change.json', source / JOURNAL):
            if present(journal):
                raise failure('Lab has an unfinished save or library move. Open Lab to finish recovery, then save and close it before migrating.', 'RECOVERY_REQUIRED')
        for path in (source / 'library', source / 'library/projects', source / 'library/files'):
            if path.is_symlink() or not path.is_dir():
                raise failure(f'The Lab library is incomplete: {path}. Recover it in Lab before migrating.')
        settings = validate_settings(read_document(source / 'library/settings.json'))
        metadata = read_document(source / 'library/metadata.json')
        if not isinstance(metadata, dict):
            raise failure('The Lab library metadata must contain a mapping.')
        session = read_document(source / 'session.json', optional=True)
        if session:
            if not isinstance(session, dict) or session.get('version') != 1 or not isinstance(session.get('state'), dict) or not isinstance(session.get('baseRevision'), str):
                raise failure('The Lab recovery session is invalid. Recover it in Lab before migrating.')
            validate_workspace(session['state'].get('workspace'))
            validate_settings(session['state'].get('settings'))
        paths = {'library': source / 'library', 'assets': source / 'assets', 'backups': source / 'backups',
                 'session': source / 'session.json', 'marker': source / '.makeproject-library.json', 'route': route_path}
        warnings = ['Unsaved Lab edits will be preserved as a recovery draft.'] if session and session.get('dirty') else []
        return paths, {'projects': sum(p.is_file() for p in entries(source / 'library/projects')),
                       'files': sum(p.is_file() for p in entries(source / 'library/files')),
                       'tokens': len(settings['custom_tokens'])}, warnings

    def _exists(self, kind):
        root = self.service.lab_root if kind == 'lab' else self.service.production_root
        names = ('library', 'session.json', 'library-location.json', '.location-change.json') if kind == 'lab' else (
            'preferences.yaml', 'project_templates', 'file_templates', 'custom_tokens.yaml', 'file_templates.yaml')
        return root.is_symlink() or any(present(root / name) for name in names)

    def review(self, kind):
        root = self.service.lab_root if kind == 'lab' else self.service.production_root
        paths, counts, warnings = ({'root': root}, {'projects': 0, 'files': 0, 'tokens': 0}, [])
        candidate = {'id': kind, 'label': 'MakeProject Lab' if kind == 'lab' else 'MakeProject 2 (PyQt)',
                     'paths': {}, **counts, 'fingerprint': '', 'warnings': warnings}
        try:
            if kind == 'lab':
                paths, counts, warnings = self._lab()
            else:
                paths, _, _, _, counts, warnings = self._pyqt()
            snapshots = {name: {'path': str(path), 'manifest': manifest(path, ignore=set() if kind == 'lab' else IGNORED)} for name, path in paths.items()}
            candidate.update(paths={name: str(path) for name, path in paths.items()}, **counts,
                             warnings=warnings, fingerprint=signature(snapshots))
        except (OSError, ValueError) as error:
            candidate.update(paths={name: str(path) for name, path in paths.items()}, error=str(error))
        return candidate

    def status(self):
        base = {'required': False, 'destination': str(self.service.root), 'candidates': []}
        if not self.service.migration_enabled or self.service.current.exists():
            return base
        base['candidates'] = [self.review(kind) for kind in ('lab', 'pyqt') if self._exists(kind)]
        base['required'] = bool(base['candidates'])
        if base['candidates']:
            usable = [item for item in base['candidates'] if not item.get('error')]
            base['recommended'] = (usable or base['candidates'])[0]['id']
        return base

    def migrate(self, request):
        from service import LibraryService, atomic_write, encoded_json, DEFAULT_SETTINGS, EMPTY_WORKSPACE, MAX_REQUEST_BYTES
        if self.service.current.exists():
            return {**self.service._snapshot(), 'alreadyInitialized': True}
        kind = request.get('source')
        if kind not in ('lab', 'pyqt', 'fresh'):
            raise failure('Choose MakeProject Lab, MakeProject 2, or a new library.')
        if not self.service.migration_enabled:
            raise failure('First-run migration is not enabled for this host.')
        candidate = {'id': 'fresh', 'paths': {}, 'fingerprint': '', 'warnings': []}
        if kind != 'fresh':
            if not self._exists(kind):
                raise failure('The selected source library is no longer available. Retry the review.')
            candidate = self.review(kind)
            if candidate.get('error'):
                raise failure(candidate['error'])
            if not candidate['fingerprint'] or request.get('fingerprint') != candidate['fingerprint']:
                raise failure('The source library changed after review. Refresh the review before migrating.', 'CONFLICT')
        for name in ENTRIES:
            if present(self.service.root / name):
                raise failure(f'The destination already contains {name}. Its data was preserved; choose or recover that library instead.', 'CONFLICT')
        stage = Path(tempfile.mkdtemp(prefix='.migration-stage-', dir=self.service.root))
        journal = self.service.root / JOURNAL
        prepared = None
        try:
            prepared = LibraryService(stage, self.service.production_root, migration_enabled=False, lab_root=self.service.lab_root)
            ui = None
            if kind == 'lab':
                paths, _, _ = self._lab()
                for key, name in (('library', 'library'), ('assets', 'assets'), ('backups', 'backups'), ('session', 'session.json'), ('marker', '.makeproject-library.json')):
                    copy_checked(paths[key], stage / name, ignore=set())
                # Only the destination service may normalize descriptors or caches.
                snapshot = prepared._snapshot()
                old_revision = snapshot['revision']
                session = deepcopy(snapshot['session'])
            elif kind == 'pyqt':
                snapshot, session, ui = self._prepare_pyqt(prepared, candidate)
                old_revision = snapshot['revision']
            else:
                prepared._commit(request.get('seed') or EMPTY_WORKSPACE, DEFAULT_SETTINGS)
                snapshot = prepared._snapshot()
                old_revision = snapshot['revision']
                session = None
            provenance = {'version': 1, 'source': kind, 'fingerprint': candidate['fingerprint'],
                          'sourcePaths': candidate['paths'], 'warnings': candidate['warnings'],
                          'completedAt': datetime.now(timezone.utc).isoformat(), 'originalsPreserved': True}
            metadata = read_document(stage / 'library/metadata.json')
            metadata['migration'] = provenance
            metadata['imported'] = kind != 'fresh'
            atomic_write(stage / 'library/metadata.json', encoded_json(metadata))
            new_revision = prepared._revision()
            if session is None:
                session = {'version': 1, 'state': {'workspace': snapshot['workspace'], 'settings': snapshot['settings'], **(ui or {})}, 'baseRevision': new_revision, 'dirty': False}
            elif session.get('baseRevision') == old_revision or not session.get('dirty'):
                session['baseRevision'] = new_revision
            if len(encoded_json(session)) > MAX_REQUEST_BYTES:
                raise failure('The copied recovery draft exceeds the 16 MiB limit. Save or reduce it in the source app and retry.', 'TOO_LARGE')
            atomic_write(stage / 'session.json', encoded_json(session))
            atomic_write(stage / 'migration.json', encoded_json(provenance))
            if not (stage / '.makeproject-library.json').exists():
                atomic_write(stage / '.makeproject-library.json', encoded_json({'format': 'makeproject-lab-library', 'version': 1, 'id': uuid.uuid4().hex}))
            prepared._snapshot()
            if kind != 'fresh':
                latest = self.review(kind)
                if latest.get('error') or latest['fingerprint'] != candidate['fingerprint']:
                    raise failure('The source library changed while copying. Save and close the source app, then retry.', 'CONFLICT')
            from storage_locations import sync_tree
            sync_tree(stage)
            items = {name: signature(manifest(stage / name, ignore=set())) for name in ENTRIES if present(stage / name)}
            # All destination names are checked again immediately before publication.
            if any(present(self.service.root / name) for name in items):
                raise failure('The destination changed during preparation. Nothing was activated.', 'CONFLICT')
            atomic_write(journal, encoded_json({'version': 1, 'stage': stage.name, 'entries': items}))
            recover(self.service)
            result = {**self.service._snapshot(), 'newlyCreated': True}
            if ui:
                result['uiPreferences'] = ui
            return result
        finally:
            if prepared is not None:
                prepared.close()
            if not journal.exists() and stage.exists():
                shutil.rmtree(stage)

    def _prepare_pyqt(self, prepared, candidate):
        from service import atomic_write, encoded_json, portable_preferences, read_workspace
        from makeproject.library import _normalize_custom_token
        paths, prefs, tokens, old_files, _, _ = self._pyqt()
        archive = prepared.root / 'backups' / ('migration-pyqt-' + uuid.uuid4().hex)
        archive.mkdir(parents=True)
        for key in ('preferences', 'tokens', 'legacyFiles'):
            copy_checked(paths[key], archive / (key + '.yaml'))
        for key in ('projects', 'files'):
            copy_checked(paths[key], archive / key)
            (archive / key).mkdir(exist_ok=True)
        for name, value in old_files.items():
            target = archive / 'files' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(target, value.encode('utf-8') if isinstance(value, str) else value)
        workspace, modes = read_workspace(archive / 'projects', archive / 'files', prepared.assets)
        interpreter = prefs.get('python_interpreter_path', '')
        if not isinstance(interpreter, str) or self._bundled_interpreter(interpreter):
            interpreter = ''
        preamble = prefs.get('python_preamble', '')
        settings = validate_settings({'python_preamble': preamble if isinstance(preamble, str) else '', 'python_interpreter': interpreter,
                                      'custom_tokens': {str(name): _normalize_custom_token(value) for name, value in tokens.items()}})
        prepared._commit(workspace, settings, imported=True, extra=json.loads(json.dumps(prefs, default=str)), modes=modes)
        ui = portable_preferences(prefs)
        destination = prefs.get('project_generation_dir')
        if isinstance(destination, str) and destination.strip() and '\0' not in destination:
            output = Path(destination).expanduser()
            if output.is_absolute():
                # An offline output drive is not permission to replace the
                # user's preference with their home folder.
                ui['defaultDestination'] = str(output)
        last = prefs.get('last_template')
        if isinstance(last, str):
            selected = next((name for name in (last, last + '.yaml', last + '.yml') if name in workspace['projects']), None)
            if selected:
                ui['project'] = selected
        ui['treeState'] = {'preview': {}}
        for collection, preference, folders in (
            ('projects', 'project_template_folders_expanded', workspace['projectFolders']),
            ('files', 'file_template_folders_expanded', workspace['folders']),
        ):
            values = prefs.get(preference)
            if isinstance(values, dict):
                ui['treeState'][collection] = [name for name in folders if values.get(name) is False]
        snapshot = prepared._snapshot()
        state = {'workspace': snapshot['workspace'], 'settings': settings, 'title': '', 'tokens': {}, 'projectDetails': {}, **ui}
        session = {'version': 1, 'state': state, 'baseRevision': snapshot['revision'], 'dirty': False}
        atomic_write(archive / 'source-manifest.json', encoded_json(candidate))
        return snapshot, session, ui


def recover(service):
    """Finish publication after interruption; library is always the final entry."""
    from service import read_json
    from storage_locations import sync_directory
    journal = service.root / JOURNAL
    data = read_json(journal)
    if data is None:
        return
    if (not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('stage'), str)
            or Path(data['stage']).name != data['stage'] or not data['stage'].startswith('.migration-stage-')
            or not isinstance(data.get('entries'), dict) or 'library' not in data['entries']
            or set(data['entries']) - set(ENTRIES)):
        raise failure('The migration recovery journal is invalid. Its files have been preserved.', 'RECOVERY_REQUIRED')
    stage = service.root / data['stage']
    if stage.is_symlink() or stage.resolve().parent != service.root.resolve():
        raise failure('The migration recovery stage is unsafe.', 'RECOVERY_REQUIRED')
    for name in ENTRIES:
        if name not in data['entries']:
            continue
        expected = data['entries'][name]
        source, target = stage / name, service.root / name
        if not isinstance(expected, str) or len(expected) != 64:
            raise failure('The migration entry fingerprint is invalid.', 'RECOVERY_REQUIRED')
        if present(source) and present(target):
            raise failure(f'Migration stopped because {name} already exists. Both copies were preserved.', 'RECOVERY_REQUIRED')
        path = source if present(source) else target
        if not present(path) or signature(manifest(path, ignore=set())) != expected:
            raise failure(f'Migration copy verification failed for {name}. Its files have been preserved.', 'RECOVERY_REQUIRED')
        if path == source:
            os.replace(source, target)
            sync_directory(service.root)
    journal.unlink()
    sync_directory(service.root)
    if stage.exists():
        shutil.rmtree(stage)
