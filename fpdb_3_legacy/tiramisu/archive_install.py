"""Install a reviewed local archive into a new directory (#1473).

No downloaded code is executed. Registration and launch are separate actions.
The staging directory is private and is removed on success, failure or cancel.
"""

from __future__ import annotations

import ctypes
import errno
import hashlib
import os
import sys
import tarfile
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from fpdb_3_legacy.tiramisu import installs
from fpdb_3_legacy.tiramisu.archive_plan import (
    MAX_ENTRIES,
    MAX_EXPANDED_BYTES,
    ArchivePlan,
    ArchivePlanError,
    _bounded_tarinfo,
    _check_zip_directory,
    _parts,
    _plan,
    _tar_entries,
    _zip_entries,
    compressed_limit,
)

_CHUNK = 1024 * 1024


class ArchiveInstallError(ValueError):
    """The reviewed archive could not be installed safely."""


class ArchiveInstallCancelled(ArchiveInstallError):
    """The user cancelled the operation."""


def _check_cancel(cancelled: Callable[[], bool]) -> None:
    if cancelled():
        raise ArchiveInstallCancelled("Installation cancelled")


def _snapshot(source: BinaryIO, snapshot: BinaryIO, expected: str,
              cancelled: Callable[[], bool], limit: int) -> None:
    """Authenticate the private copy that will actually be extracted."""
    digest = hashlib.sha256()
    size = 0
    while True:
        _check_cancel(cancelled)
        chunk = source.read(_CHUNK)
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            raise ArchiveInstallError("Archive exceeds the compressed size limit")
        digest.update(chunk)
        snapshot.write(chunk)
    if digest.hexdigest() != expected:
        raise ArchiveInstallError("Archive changed since review")
    snapshot.seek(0)


@contextmanager
def _open_archive(stream: BinaryIO, name: str, max_entries: int) -> Iterator[zipfile.ZipFile | tarfile.TarFile]:
    stream.seek(0)
    if name.lower().endswith(".zip"):
        _check_zip_directory(stream, max_entries)
        with zipfile.ZipFile(stream) as archive:
            yield archive
    elif name.lower().endswith((".tar.gz", ".tgz")):
        with tarfile.open(fileobj=stream, mode="r:gz", tarinfo=_bounded_tarinfo(max_entries)) as archive:
            yield archive
    else:
        raise ArchiveInstallError("Expected a ZIP or tar.gz archive")


def _members(archive: zipfile.ZipFile | tarfile.TarFile):
    if isinstance(archive, zipfile.ZipFile):
        return archive.infolist()
    return archive.getmembers()


def _member_info(member):
    if isinstance(member, zipfile.ZipInfo):
        return member.filename, member.is_dir(), member.file_size, member.external_attr >> 16
    return member.name, member.isdir(), member.size, member.mode


def _open_member(archive, member):
    if isinstance(archive, zipfile.ZipFile):
        return archive.open(member)
    stream = archive.extractfile(member)
    if stream is None:
        raise ArchiveInstallError("Archive entry cannot be read")
    return stream


def _copy_bytes(source, target, expected: int, cancelled: Callable[[], bool]) -> None:
    written = 0
    while True:
        _check_cancel(cancelled)
        chunk = source.read(_CHUNK)
        if not chunk:
            break
        written += len(chunk)
        if written > expected:
            raise ArchiveInstallError("Archive entry exceeds its declared size")
        target.write(chunk)
    if written != expected:
        raise ArchiveInstallError("Archive entry is incomplete")


def _stage(archive, root: tuple[str, ...], target: Path, cancelled: Callable[[], bool]) -> None:
    for member in _members(archive):
        _check_cancel(cancelled)
        name, directory, size, mode = _member_info(member)
        if directory and name in {".", "./"}:
            continue
        parts = _parts(name)
        if parts[:len(root)] != root:
            continue
        relative = parts[len(root):]
        if not relative:
            continue
        destination = target.joinpath(*relative)
        if directory:
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        with _open_member(archive, member) as source, destination.open("xb") as output:
            _copy_bytes(source, output, size, cancelled)
        destination.chmod(0o700 if mode & 0o111 else 0o600)


def _publish(source: Path, destination: Path, cancelled: Callable[[], bool]) -> None:
    """Atomically move the verified directory without replacing any existing path."""
    _check_cancel(cancelled)
    if sys.platform == "win32":
        # Windows rename refuses an existing destination.
        os.rename(source, destination)
        return
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith("linux") and hasattr(library, "renameat2"):
        rename = library.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1)  # RENAME_NOREPLACE
    elif sys.platform == "darwin" and hasattr(library, "renamex_np"):
        rename = library.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(os.fsencode(source), os.fsencode(destination), 4)  # RENAME_EXCL
    else:
        raise OSError(errno.ENOTSUP, "Atomic no-replace directory publication is unavailable")
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))


def _selected_root(expected: ArchivePlan, root: str | None) -> str:
    if not expected.sha256:
        raise ArchiveInstallError("A reviewed archive fingerprint is required")
    if root is None:
        if len(expected.roots) != 1:
            raise ArchiveInstallError("Choose one unambiguous installation root")
        root = expected.roots[0]
    if root not in expected.roots:
        raise ArchiveInstallError("The selected root was not in the reviewed plan")
    return root


def install_archive(
    archive_path: str | Path,
    destination: str | Path,
    *,
    expected: ArchivePlan,
    root: str | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    max_entries: int = MAX_ENTRIES,
    max_bytes: int = MAX_EXPANDED_BYTES,
) -> Path:
    """Install exactly the reviewed root, refusing changed archives and existing destinations."""
    root = _selected_root(expected, root)
    root_parts = () if root == "." else _parts(root)
    is_app = bool(root_parts and root_parts[-1].casefold().endswith(".app"))
    archive_path = Path(archive_path)
    destination = Path(destination).absolute()
    if is_app and destination.suffix.casefold() != ".app":
        raise ArchiveInstallError("A macOS application destination must end in .app")
    try:
        _check_cancel(cancelled)
        with archive_path.open("rb") as original, tempfile.TemporaryFile(dir=destination.parent) as stream:
            # Include archive headers and compression overhead in the compressed limit.
            _snapshot(original, stream, expected.sha256, cancelled, compressed_limit(max_entries, max_bytes))
            with _open_archive(stream, archive_path.name, max_entries) as checked:
                entries = _zip_entries(checked) if isinstance(checked, zipfile.ZipFile) else _tar_entries(checked)
                current = _plan(entries, max_entries, max_bytes)
                if (current.roots, current.entry_count, current.expanded_bytes) != (
                    expected.roots, expected.entry_count, expected.expanded_bytes
                ):
                    raise ArchiveInstallError("Archive layout changed since review")
                with tempfile.TemporaryDirectory(prefix=".fpdb-stage-", dir=destination.parent) as temporary:
                    staged = Path(temporary) / (root_parts[-1] if is_app else "copy")
                    staged.mkdir(mode=0o700)
                    _stage(checked, root_parts, staged, cancelled)
                    if installs.layout_kind(staged) is None:
                        raise ArchiveInstallError("Extracted files do not form an FPDB installation")
                    _publish(staged, destination, cancelled)
    except (OSError, EOFError, RuntimeError, tarfile.TarError, zipfile.BadZipFile, ArchivePlanError) as exc:
        raise ArchiveInstallError(f"Unable to install archive: {exc}") from exc
    return destination
