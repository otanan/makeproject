"""Copy Finder files and folders into the library without replacing templates."""

import ctypes
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

from . import library


def _check_name(name: str):
    if (not name or name in library.IGNORED_TEMPLATE_FILES
            or name.startswith(("._", ".makeproject-"))
            or "\\" in name or name != name.strip()):
        raise ValueError(f"This filename cannot be used as a template: {name}")


def _destination(folder: str | None) -> tuple[Path, Path]:
    root = library.get_file_templates_dir().resolve(strict=True)
    if folder:
        destination = library._contained_path(root, folder)
        if destination is None:
            raise ValueError("The import folder must be inside the file template library.")
        relative_folder = destination.relative_to(root)
        if any(part in library.IGNORED_TEMPLATE_DIRS for part in relative_folder.parts):
            raise ValueError("Files cannot be imported into a hidden library folder.")
        destination = destination.resolve(strict=True)
    else:
        destination = root
    if not destination.is_dir():
        raise NotADirectoryError(f"The import folder does not exist: {folder or '/'}")
    return root, destination


def _same_file(source: Path, destination: Path) -> bool:
    if destination.is_symlink():
        return False
    try:
        return destination.samefile(source)
    except FileNotFoundError:
        return False


def _check_containment(destination: Path, root: Path):
    try:
        destination.resolve(strict=True).relative_to(root)
    except ValueError as error:
        raise ValueError("The import folder is no longer inside the library.") from error


def _copy_contents(source: Path, outgoing):
    with source.open("rb") as incoming:
        metadata = os.fstat(incoming.fileno())
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(f"Only regular files can be imported: {source.name}")
        shutil.copyfileobj(incoming, outgoing, length=1024 * 1024)
        outgoing.flush()
        os.fchmod(outgoing.fileno(), stat.S_IMODE(metadata.st_mode) & 0o777)


def import_file(source: Path, folder: str | None = None) -> str:
    """Import one regular file and return its name relative to the library.

    ``folder`` names an existing library folder, or is None for the root.
    Source symlinks are copied as ordinary files. Collisions keep both files;
    dropping a file already in this destination is a harmless no-op.
    Invalid paths and unsupported files raise ValueError or OSError.
    """
    source = Path(source).absolute()
    if not source.is_file():
        raise ValueError(f"Only regular files can be imported: {source.name}")
    _check_name(source.name)
    root, destination = _destination(folder)
    original = destination / source.name
    if _same_file(source, original):
        return original.relative_to(root).as_posix()

    # Finish the streamed copy before publishing it. Linking the completed file
    # is atomic and refuses to clobber a name created concurrently by another
    # import, Finder, or a sync service.
    staged_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".makeproject-import-", dir=destination,
            delete=False,
        ) as staged:
            staged_path = Path(staged.name)
            _copy_contents(source, staged)

        _check_containment(destination, root)

        candidate = original
        number = 2
        while True:
            try:
                os.link(staged_path, candidate)
                break
            except FileExistsError:
                candidate = destination / f"{source.stem} ({number}){source.suffix}"
                number += 1
        library._invalidate_template_cache()
        return candidate.relative_to(root).as_posix()
    finally:
        if staged_path is not None:
            staged_path.unlink(missing_ok=True)


def _validate_folder_entries(directory: str, names: list[str]) -> set[str]:
    for name in names:
        path = Path(directory) / name
        if path.is_symlink():
            raise ValueError(f"Folder imports cannot include symbolic links: {path}")
        if not path.is_dir() and not path.is_file():
            raise ValueError(f"Folder imports can contain only files and folders: {path}")
    # Nothing is omitted: hidden metadata remains part of a folder copy even
    # when the template library hides it from its inventory.
    return set()


def _copy_tree_file(source: str, destination: str):
    source = Path(source)
    # Copytree's ignore callback rejects links before descent; check again when
    # opening each file in case the source was changed during a large import.
    if source.is_symlink():
        raise ValueError(f"Folder imports cannot include symbolic links: {source}")
    with Path(destination).open("xb") as outgoing:
        _copy_contents(source, outgoing)
    return destination


def _publish_directory(source: Path, destination: Path):
    if sys.platform == "darwin":
        # macOS rename(2): RENAME_EXCL (0x4) publishes the entire staged tree
        # atomically, returning EEXIST even when the other folder is empty.
        rename = ctypes.CDLL(None, use_errno=True).renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(os.fsencode(source), os.fsencode(destination), 0x4) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(destination))
        return

    # On other platforms reserve the name exclusively, then copy into it.
    # File writes also use exclusive creation, and failure removes our folder.
    destination.mkdir()
    try:
        shutil.copytree(source, destination, dirs_exist_ok=True,
                        copy_function=_copy_tree_file)
    except BaseException:
        shutil.rmtree(destination)
        raise


def import_path(source: Path, folder: str | None = None) -> str:
    """Import a file or recursive folder, returning its relative library name.

    Folder imports keep nested and empty folders, dotfiles, and metadata.
    Symbolic links within a folder are rejected instead of following references
    outside the dropped tree.
    """
    source = Path(source).absolute()
    if not source.is_dir():
        return import_file(source, folder)
    if source.is_symlink():
        raise ValueError("Import the original folder instead of a symbolic link.")
    _check_name(source.name)
    if source.name in library.IGNORED_TEMPLATE_DIRS:
        raise ValueError("Version-control metadata cannot be imported as a template folder.")
    root, destination = _destination(folder)
    original = destination / source.name
    if _same_file(source, original):
        return original.relative_to(root).as_posix()
    source = source.resolve(strict=True)
    if destination.is_relative_to(source):
        raise ValueError("A folder cannot be imported into itself or one of its subfolders.")

    with tempfile.TemporaryDirectory(prefix=".makeproject-import-", dir=destination) as temporary:
        staged = Path(temporary) / source.name
        shutil.copytree(source, staged, copy_function=_copy_tree_file,
                        ignore=_validate_folder_entries)
        _check_containment(destination, root)
        candidate = original
        number = 2
        while True:
            try:
                _publish_directory(staged, candidate)
                break
            except FileExistsError:
                candidate = destination / f"{source.name} ({number})"
                number += 1
    library._invalidate_template_cache()
    return candidate.relative_to(root).as_posix()
