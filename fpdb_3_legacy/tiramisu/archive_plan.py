"""Read-only planning for local Tiramisu archives (#1473).

Plans describe archive metadata only. An extractor must still check the
archive identity and enforce limits while copying the actual bytes.
"""

from __future__ import annotations

import stat
import tarfile
import unicodedata
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

MAX_ENTRIES = 100_000
MAX_EXPANDED_BYTES = 4 * 1024**3
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class ArchivePlanError(ValueError):
    """The archive cannot be safely planned."""


@dataclass(frozen=True)
class ArchivePlan:
    """Candidate roots are relative to the archive, and may be ambiguous."""

    roots: tuple[str, ...]
    entry_count: int
    expanded_bytes: int


def _parts(name: str) -> tuple[str, ...]:
    # Reject Windows separators and drive prefixes on every platform.
    if not name or len(name) > 4096 or name.startswith("/") or "\\" in name or ":" in name or "\x00" in name:
        raise ArchivePlanError("Unsafe archive path")
    parts = name.removesuffix("/").split("/")
    while parts and parts[0] == ".":
        parts.pop(0)
    if not parts or len(parts) > 128 or any(
        not part or part in {".", ".."} or part.endswith((".", " "))
        or part.split(".")[0].casefold() in _RESERVED
        or any(ord(char) < 32 for char in part)
        for part in parts
    ):
        raise ArchivePlanError("Unsafe archive path")
    return tuple(parts)


def _plan(entries: Iterable[tuple[str, bool, int]], max_entries: int, max_bytes: int) -> ArchivePlan:
    paths: dict[tuple[str, ...], tuple[tuple[str, ...], bool]] = {}
    count = size = 0
    for name, directory, length in entries:
        count += 1
        if count > max_entries or length < 0:
            raise ArchivePlanError("Archive entry limit exceeded or invalid size")
        size += length
        if size > max_bytes:
            raise ArchivePlanError("Archive expanded size limit exceeded")
        # A tar created with "." may contain its root directory.
        if directory and name in {".", "./"}:
            continue
        parts = _parts(name)
        key = tuple(unicodedata.normalize("NFC", part).casefold() for part in parts)
        if key in paths:
            raise ArchivePlanError("Duplicate archive path")
        paths[key] = (parts, directory)
    _check_prefixes(paths)
    return ArchivePlan(_candidate_roots(paths.values()), count, size)


def _check_prefixes(paths: dict[tuple[str, ...], tuple[tuple[str, ...], bool]]) -> None:
    # Check implicit directories as well as explicitly listed ones.
    spelling: dict[tuple[str, ...], tuple[str, ...]] = {}
    for key, (parts, _) in paths.items():
        for depth in range(1, len(key) + 1):
            prefix = key[:depth]
            if prefix in spelling and spelling[prefix] != parts[:depth]:
                raise ArchivePlanError("Conflicting archive path spelling")
            spelling[prefix] = parts[:depth]
            if depth < len(key) and prefix in paths and not paths[prefix][1]:
                raise ArchivePlanError("Archive file used as directory")


def _candidate_roots(paths: Iterable[tuple[tuple[str, ...], bool]]) -> tuple[str, ...]:
    paths = tuple(paths)
    files = {parts for parts, directory in paths if not directory}
    directories = {parts[:i] for parts in files for i in range(len(parts))}
    directories.update(parts for parts, directory in paths if directory)
    roots = set()
    for folder in directories:
        if (folder + ("pyproject.toml",) in files
                and folder + ("fpdb_3_legacy", "fpdb.pyw") in files):
            roots.add(folder)
        executable = any(folder + (name,) in files for name in ("fpdb", "fpdb.exe"))
        support = any(folder + suffix in directories for suffix in (
            ("fpdb_3_legacy",), ("gfx",), ("_internal", "fpdb_3_legacy"), ("_internal", "gfx"),
        ))
        if executable and support:
            roots.add(folder)
        if folder and folder[-1].endswith(".app") and folder + ("Contents", "MacOS", "fpdb") in files:
            if any(folder + suffix in directories for suffix in (
                ("Contents", "Resources", "fpdb_3_legacy"), ("Contents", "Frameworks", "fpdb_3_legacy"),
                ("Contents", "Resources", "gfx"), ("Contents", "Frameworks", "gfx"),
            )):
                roots.add(folder)
    return tuple(sorted("/".join(root) or "." for root in roots))


def _zip_entries(archive: zipfile.ZipFile):
    for item in archive.infolist():
        if item.orig_filename != item.filename:
            raise ArchivePlanError("Unsafe archive path")
        mode = item.external_attr >> 16
        kind = stat.S_IFMT(mode)
        if kind not in (0, stat.S_IFDIR, stat.S_IFREG) or (kind == stat.S_IFDIR and not item.is_dir()):
            raise ArchivePlanError("Links and special files are not supported")
        yield item.filename, item.is_dir(), item.file_size


def _tar_entries(archive: tarfile.TarFile):
    for item in archive:
        if not (item.isfile() or item.isdir()):
            raise ArchivePlanError("Links and special files are not supported")
        yield item.name, item.isdir(), item.size


def plan_archive(path: str | Path, *, max_entries: int = MAX_ENTRIES,
                 max_bytes: int = MAX_EXPANDED_BYTES) -> ArchivePlan:
    """Inspect a ZIP or gzip-compressed tar without extracting or running it."""
    if max_entries < 1 or max_bytes < 0:
        raise ValueError("Invalid archive limits")
    path = Path(path)
    try:
        if path.name.lower().endswith(".zip"):
            with zipfile.ZipFile(path) as archive:
                return _plan(_zip_entries(archive), max_entries, max_bytes)
        if path.name.lower().endswith((".tar.gz", ".tgz")):
            with tarfile.open(path, "r:gz") as archive:
                return _plan(_tar_entries(archive), max_entries, max_bytes)
    except (OSError, EOFError, tarfile.TarError, zipfile.BadZipFile) as exc:
        raise ArchivePlanError("Unreadable or malformed archive") from exc
    raise ArchivePlanError("Expected a ZIP or tar.gz archive")
