"""Immutable, content-addressed binary files; only descriptors cross the bridge.

Blobs deliberately outlive library edits so recovery sessions, undo and reviewed
output jobs retain the exact bytes they captured. Live library files are copies,
never hard links into this store.
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import uuid

MAX_ASSET_BYTES = 2 * 1024 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
BINARY_EXTENSIONS = {'.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.icns', '.bmp', '.tif', '.tiff', '.heic', '.heif', '.avif', '.svgz'}


class AssetError(ValueError):
    code = 'INVALID_ASSET'


def descriptor(value):
    if (not isinstance(value, dict) or set(value) != {'assetId', 'size'}
            or not isinstance(value.get('assetId'), str)
            or re.fullmatch(r'[a-f0-9]{32}:[a-f0-9]{64}', value['assetId']) is None
            or type(value.get('size')) is not int or not 0 <= value['size'] <= MAX_ASSET_BYTES):
        raise AssetError('Invalid binary asset reference.')
    return {'assetId': value['assetId'], 'size': value['size']}


def identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def digest_file(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(CHUNK_BYTES), b''):
            result.update(block)
    return result.hexdigest()


class AssetStore:
    def __init__(self, root):
        self.root = Path(root) / 'assets'
        self._verified = {}
        self._sources = {}
        self._uploads = {}

    def _namespace(self, create=False):
        if self.root.is_symlink():
            raise AssetError('The binary asset store cannot be a symbolic link.')
        marker = self.root / 'namespace'
        if create:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                with marker.open('x') as stream:
                    stream.write(uuid.uuid4().hex)
                    stream.flush()
                    os.fsync(stream.fileno())
                sync_directory(self.root)
            except FileExistsError:
                pass
        if marker.is_symlink() or not marker.is_file():
            raise AssetError('This library has no binary asset store. Reload the library.')
        value = marker.read_text()
        if re.fullmatch(r'[a-f0-9]{32}', value) is None:
            raise AssetError('The binary asset store identity is invalid.')
        return value

    def resolve(self, value):
        value = descriptor(value)
        namespace, digest = value['assetId'].split(':')
        if namespace != self._namespace():
            raise AssetError('This binary belongs to a different library. Reload before using it.')
        path = self.root / digest
        if path.is_symlink() or not path.is_file():
            raise AssetError('A binary asset is missing. Your saved templates have not been changed.')
        info = path.stat()
        if info.st_size != value['size']:
            raise AssetError('A binary asset changed unexpectedly. Your saved templates have not been changed.')
        signature = identity(info)
        if self._verified.get(digest) != signature:
            if digest_file(path) != digest or identity(path.stat()) != signature:
                raise AssetError('A binary asset failed its integrity check.')
            self._verified[digest] = signature
        return path

    def ingest(self, source):
        source = Path(source)
        if source.is_symlink():
            raise AssetError('Symbolic links cannot be imported as binary assets.')
        namespace = self._namespace(create=True)
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        with os.fdopen(os.open(source, flags), 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_ASSET_BYTES:
                raise AssetError('Binary assets must be regular files smaller than 2 GiB.')
            signature = identity(before)
            cached = self._sources.get(str(source))
            if cached and cached[0] == signature:
                self.resolve(cached[1])
                return dict(cached[1])
            fd, name = tempfile.mkstemp(prefix='.ingest-', dir=self.root)
            temporary = Path(name)
            digest = hashlib.sha256()
            try:
                with os.fdopen(fd, 'wb') as output:
                    copied = 0
                    for block in iter(lambda: stream.read(CHUNK_BYTES), b''):
                        copied += len(block)
                        if copied > before.st_size:
                            raise AssetError('The imported file grew while being copied. Try again.')
                        digest.update(block)
                        output.write(block)
                    output.flush()
                    os.fsync(output.fileno())
                if identity(os.fstat(stream.fileno())) != signature or identity(source.stat()) != signature:
                    raise AssetError('The imported file changed while being copied. Try again.')
                value = {'assetId': namespace + ':' + digest.hexdigest(), 'size': before.st_size}
                target = self.root / digest.hexdigest()
                if target.exists():
                    self.resolve(value)
                else:
                    temporary.chmod(0o444)
                    os.replace(temporary, target)
                    sync_directory(self.root)
                if len(self._sources) > 2048:
                    self._sources.clear()
                self._sources[str(source)] = (signature, value)
                return dict(value)
            finally:
                temporary.unlink(missing_ok=True)

    def from_bytes(self, content):
        self._namespace(create=True)
        fd, name = tempfile.mkstemp(prefix='.bytes-', dir=self.root)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(content)
            return self.ingest(Path(name))
        finally:
            Path(name).unlink(missing_ok=True)

    def materialize_snapshot(self, value, target):
        source = self.resolve(value)
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.unlink(missing_ok=True)
        # APFS copy-on-write cloning keeps the renderer independent without
        # reading or allocating an entire large image on every worker restart.
        import sys
        if sys.platform == 'darwin':
            import ctypes
            clonefile = ctypes.CDLL(None, use_errno=True).clonefile
            clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
            clonefile.restype = ctypes.c_int
            before = identity(source.stat())
            if clonefile(os.fsencode(source), os.fsencode(target), 0) == 0:
                if identity(source.stat()) != before:
                    target.unlink(missing_ok=True)
                    raise AssetError('A binary asset changed while creating the snapshot.')
                with target.open('rb') as stream:
                    os.fsync(stream.fileno())
                return
        self.copy(value, target)

    def copy(self, value, target, check=None):
        source = self.resolve(value)
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        with source.open('rb') as incoming, target.open('wb') as outgoing:
            digest = hashlib.sha256()
            copied = 0
            for block in iter(lambda: incoming.read(CHUNK_BYTES), b''):
                copied += len(block)
                if copied > value['size']:
                    raise AssetError('A binary asset grew during copying.')
                if check is not None:
                    check()
                digest.update(block)
                outgoing.write(block)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        if digest.hexdigest() != value['assetId'].split(':')[1] or target.stat().st_size != value['size']:
            target.unlink(missing_ok=True)
            raise AssetError('A binary asset changed during copying. No output was published.')

    def upload(self, request):
        action = request['action']
        if action == 'asset_upload_start':
            size = request.get('size')
            if type(size) is not int or not 0 <= size <= MAX_ASSET_BYTES or len(self._uploads) >= 32:
                raise AssetError('Choose at most 32 pending binary files, each smaller than 2 GiB.')
            self._namespace(create=True)
            upload_id = uuid.uuid4().hex
            fd, name = tempfile.mkstemp(prefix='.upload-', dir=self.root)
            os.close(fd)
            info = Path(name).stat()
            self._uploads[upload_id] = (Path(name), size, (info.st_dev, info.st_ino))
            return {'uploadId': upload_id}
        upload_id = request.get('uploadId')
        if upload_id not in self._uploads:
            raise AssetError('This binary upload expired. Please select the file again.')
        path, size, original = self._uploads[upload_id]
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != original:
            raise AssetError('The binary upload file was replaced. Please select it again.')
        if action == 'asset_upload_cancel':
            path.unlink(missing_ok=True)
            del self._uploads[upload_id]
            return {'cancelled': True}
        if action == 'asset_upload_chunk':
            data = base64.b64decode(request.get('data', ''), validate=True)
            if len(data) > CHUNK_BYTES or request.get('offset') != path.stat().st_size or path.stat().st_size + len(data) > size:
                raise AssetError('The binary upload chunk has an invalid size or offset.')
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0))
            with os.fdopen(fd, 'ab') as stream:
                info = os.fstat(stream.fileno())
                if (info.st_dev, info.st_ino) != original or info.st_size != request.get('offset'):
                    raise AssetError('The binary upload changed while appending a chunk.')
                stream.write(data)
            return {'offset': path.stat().st_size}
        if action != 'asset_upload_finish' or path.stat().st_size != size:
            raise AssetError('The binary upload is incomplete.')
        value = self.ingest(path)
        path.unlink()
        del self._uploads[upload_id]
        return value

    def close(self):
        for path, _, _ in self._uploads.values():
            path.unlink(missing_ok=True)
        self._uploads.clear()


def worker_store(request):
    """Resolve only host-supplied roots, never filesystem paths in a request."""
    direct = os.environ.get('MAKEPROJECT_LAB_ASSET_ROOT')
    if direct:
        return AssetStore(direct)
    bootstrap = Path(os.environ.get('MAKEPROJECT_LIBRARY_DIR') or os.environ.get('MAKEPROJECT_LAB_DATA_DIR') or Path.home() / 'Library/Application Support/MakeProject Library')
    route_path = bootstrap / 'library-location.json'
    if route_path.is_symlink():
        raise AssetError('The library location setting cannot be a symbolic link.')
    route = json.loads(route_path.read_text()) if route_path.exists() else {'root': str(bootstrap), 'token': ''}
    if request.get('expectedLocation', '') != route['token']:
        raise AssetError('The library location changed. Reload before previewing these templates.')
    root = Path(route['root'])
    if root.is_symlink():
        raise AssetError('The library cannot be a symbolic link.')
    return AssetStore(root)
