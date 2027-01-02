"""Read-only planning for local Tiramisu archives (#1473).

Plans describe archive metadata only. An extractor must still check the
archive identity and enforce limits while copying the actual bytes.
The Tiramisu launcher and System Build Manager concept credits Beezus Fuffoon.
"""

from __future__ import annotations

import hashlib
import os
import stat
import struct
import tarfile as tar_module
import unicodedata
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

MAX_ENTRIES = 100_000
MAX_EXPANDED_BYTES = 4 * 1024**3
MAX_METADATA_BYTES = 16 * 1024**2
MAX_PATH_NODES = 250_000
_RESERVED = {"con", "prn", "aux", "nul", *(f"{p}{i}" for p in ("com", "lpt") for i in "123456789¹²³")}
ArchiveIdentity = tuple[int, int, int, int, int]


class ArchivePlanError(ValueError):
    """The archive cannot be safely planned."""


@dataclass(frozen=True)
class ArchivePlan:
    """Candidate roots are relative to the archive, and may be ambiguous."""

    roots: tuple[str, ...]
    entry_count: int
    expanded_bytes: int
    sha256: str = ""
    entries: tuple[str, ...] = ()
    identity: ArchiveIdentity | None = None


def archive_identity(info: os.stat_result) -> ArchiveIdentity:
    """Identify the reviewed file as well as its content metadata."""
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _parts(name: str) -> tuple[str, ...]:
    # Reject Windows separators and drive prefixes on every platform.
    if not name or len(name) > 4096:
        raise ArchivePlanError("Unsafe archive path")
    if name.startswith("/") or "\\" in name or ":" in name or "\x00" in name:
        raise ArchivePlanError("Unsafe archive path")
    parts = name.removesuffix("/").split("/")
    while parts and parts[0] == ".":
        parts.pop(0)
    if not parts or len(parts) > 64 or any(
        not part or part in {".", ".."} or part.casefold() == ".git" or part.endswith((".", " "))
        or part.split(".")[0].casefold() in _RESERVED
        or any(ord(char) < 32 or char in '<>"|?*' for char in part)
        for part in parts
    ):
        raise ArchivePlanError("Unsafe archive path")
    return tuple(parts)


def _plan(entries: Iterable[tuple[str, bool, int]], max_entries: int, max_bytes: int) -> ArchivePlan:
    tree = _Node("")
    preview = []
    count = size = metadata = nodes = 0
    for name, directory, length in entries:
        count += 1
        if count > max_entries or length < 0:
            raise ArchivePlanError("Archive entry limit exceeded or invalid size")
        size += length
        if size > max_bytes:
            raise ArchivePlanError("Archive expanded size limit exceeded")
        metadata += len(name.encode("utf-8"))
        if metadata > MAX_METADATA_BYTES:
            raise ArchivePlanError("Archive path metadata limit exceeded")
        # A tar created with "." may contain its root directory.
        if directory and name in {".", "./"}:
            continue
        parts = _parts(name)
        preview.append("/".join(parts) + ("/" if directory else ""))
        nodes += _insert(tree, parts, directory)
        if nodes > MAX_PATH_NODES:
            raise ArchivePlanError("Archive path metadata limit exceeded")
    return ArchivePlan(_candidate_roots(tree), count, size, entries=tuple(sorted(preview)))


@dataclass
class _Node:
    name: str
    explicit: bool | None = None  # True for a directory, False for a file.
    children: dict[str, _Node] = field(default_factory=dict)


def _insert(root: _Node, parts: tuple[str, ...], directory: bool) -> int:
    node = root
    created = 0
    for part in parts:
        if node.explicit is False:
            raise ArchivePlanError("Archive file used as directory")
        key = unicodedata.normalize("NFC", part).casefold()
        child = node.children.get(key)
        if child is None:
            child = node.children[key] = _Node(part)
            created += 1
        if child.name != part:
            raise ArchivePlanError("Conflicting archive path spelling")
        node = child
    if node.explicit is not None or (not directory and node.children):
        raise ArchivePlanError("Duplicate archive path or file used as directory")
    node.explicit = directory
    return created


def _lookup(node: _Node, *parts: str) -> _Node | None:
    current: _Node | None = node
    for part in parts:
        if current is None:
            break
        current = current.children.get(part.casefold())
    return current


def _candidate_roots(root: _Node) -> tuple[str, ...]:
    roots: list[str] = []

    def file(node: _Node, *parts: str) -> bool:
        found = _lookup(node, *parts)
        return found is not None and found.explicit is False

    def directory(node: _Node, *parts: str) -> bool:
        found = _lookup(node, *parts)
        return found is not None and found.explicit is not False

    def visit(node: _Node, path: tuple[str, ...]) -> None:
        if path and path[-1].casefold().endswith(".app"):
            found = file(node, "Contents", "MacOS", "fpdb") and any(
                directory(node, "Contents", location, support)
                for location in ("Resources", "Frameworks") for support in ("fpdb_3_legacy", "gfx")
            )
        else:
            source = file(node, "pyproject.toml") and file(node, "fpdb_3_legacy", "fpdb.pyw")
            packaged = any(file(node, name) for name in ("fpdb", "fpdb.exe")) and any(
                directory(node, *suffix) for suffix in (
                    ("fpdb_3_legacy",), ("gfx",), ("_internal", "fpdb_3_legacy"), ("_internal", "gfx"),
                )
            )
            found = source or packaged
        if found:
            roots.append("/".join(path) or ".")
        for child in node.children.values():
            if child.explicit is not False:
                visit(child, (*path, child.name))

    visit(root, ())
    return tuple(sorted(roots))


def _zip_entries(archive: zipfile.ZipFile):
    for item in archive.infolist():
        if item.orig_filename != item.filename:
            raise ArchivePlanError("Unsafe archive path")
        mode = item.external_attr >> 16
        kind = stat.S_IFMT(mode)
        invalid_kind = kind not in (0, stat.S_IFDIR, stat.S_IFREG)
        invalid_directory = (kind == stat.S_IFDIR and not item.is_dir()) or (
            item.is_dir() and (kind == stat.S_IFREG or item.file_size != 0)
        )
        if invalid_kind or invalid_directory:
            raise ArchivePlanError("Links and special files are not supported")
        yield item.filename, item.is_dir(), item.file_size


def _check_zip_directory(stream, max_entries: int) -> None:
    # The standard library reads the entire central directory during ZipFile
    # construction. Inspect its bounded end record and headers first.
    end = getattr(zipfile, "_EndRecData")(stream)
    if not end or end[1] or end[2] or end[3] != end[4]:
        raise ArchivePlanError("Unreadable or malformed multi-disk ZIP")
    size, count, location = end[5], end[4], end[9]
    if size > MAX_METADATA_BYTES or count > max_entries or location < size:
        raise ArchivePlanError("ZIP metadata or entry limit exceeded")
    stream.seek(location - size)
    remaining = size
    seen = 0
    while remaining:
        header = stream.read(46)
        if remaining < 46 or len(header) != 46 or header[:4] != b"PK\x01\x02":
            raise ArchivePlanError("Malformed ZIP central directory")
        length = sum(struct.unpack_from("<HHH", header, 28))
        remaining -= 46 + length
        seen += 1
        if remaining < 0 or seen > max_entries:
            raise ArchivePlanError("ZIP metadata or entry limit exceeded")
        stream.seek(length, 1)
    if seen != count:
        raise ArchivePlanError("Malformed ZIP entry count")
    stream.seek(0)


def _check_tar_extension(size: int, metadata: int, depth: int, records: int, max_entries: int) -> None:
    if size < 0 or size > 64 * 1024 or metadata > MAX_METADATA_BYTES or depth > 16 or records > max_entries * 2:
        raise ArchivePlanError("Tar metadata limit exceeded")


def _bounded_tarinfo(max_entries: int):
    metadata = records = depth = 0

    class BoundedTarInfo(tar_module.TarInfo):
        @classmethod
        def fromtarfile(cls, tarfile):
            archive = tarfile
            block = archive.fileobj.read(tar_module.BLOCKSIZE)
            if block == bytes(tar_module.BLOCKSIZE):
                if archive.fileobj.read(tar_module.BLOCKSIZE) != bytes(tar_module.BLOCKSIZE):
                    raise ArchivePlanError("Truncated tar end marker")
                raise getattr(tar_module, "EOFHeaderError")("end of tar")
            try:
                item = cls.frombuf(block, archive.encoding, archive.errors)
            except tar_module.HeaderError as exc:
                raise ArchivePlanError("Malformed or truncated tar header") from exc
            item.offset = archive.fileobj.tell() - tar_module.BLOCKSIZE
            return getattr(item, "_proc_member")(archive)

        def _proc_member(self, tarfile):
            nonlocal metadata, records, depth
            if self.type == tar_module.GNUTYPE_SPARSE:
                raise ArchivePlanError("Sparse tar entries are not supported")
            extension = self.type in (
                tar_module.GNUTYPE_LONGNAME, tar_module.GNUTYPE_LONGLINK,
                tar_module.XHDTYPE, tar_module.XGLTYPE, tar_module.SOLARIS_XHDTYPE,
            )
            if extension:
                metadata += self.size
                records += 1
                depth += 1
                _check_tar_extension(self.size, metadata, depth, records, max_entries)
            try:
                return getattr(super(), "_proc_member")(tarfile)
            finally:
                if extension:
                    depth -= 1

        def _proc_gnusparse_00(self, *args):
            raise ArchivePlanError("Sparse tar entries are not supported")

        _proc_gnusparse_01 = _proc_gnusparse_00
        _proc_gnusparse_10 = _proc_gnusparse_00

    return BoundedTarInfo


def _tar_entries(archive: tar_module.TarFile):
    for item in archive:
        if not (item.isfile() or item.isdir()):
            raise ArchivePlanError("Links and special files are not supported")
        yield item.name, item.isdir(), item.size


def compressed_limit(max_entries: int, max_bytes: int) -> int:
    """Allow for archive headers and compression overhead in both phases."""
    return max_bytes + 32 * 1024**2 + max_entries * 1024


def archive_digest(stream: BinaryIO, *, max_bytes: int | None = None) -> str:
    """Hash the open archive and rewind it, optionally bounding bytes read."""
    stream.seek(0)
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = stream.read(1024 * 1024 if max_bytes is None else min(1024 * 1024, max_bytes - size + 1))
        if not chunk:
            break
        size += len(chunk)
        if max_bytes is not None and size > max_bytes:
            raise ArchivePlanError("Archive exceeds the compressed size limit")
        digest.update(chunk)
    stream.seek(0)
    return digest.hexdigest()


def plan_archive(path: str | Path, *, max_entries: int = MAX_ENTRIES,
                 max_bytes: int = MAX_EXPANDED_BYTES) -> ArchivePlan:
    """Inspect a ZIP or gzip-compressed tar without extracting or running it."""
    if max_entries < 1 or max_bytes < 0:
        raise ValueError("Invalid archive limits")
    path = Path(path)
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            identity = archive_identity(info)
            limit = compressed_limit(max_entries, max_bytes)
            if info.st_size > limit:
                raise ArchivePlanError("Archive exceeds the compressed size limit")
            checksum = archive_digest(stream, max_bytes=limit)
            if path.name.lower().endswith(".zip"):
                _check_zip_directory(stream, max_entries)
                with zipfile.ZipFile(stream) as archive:
                    result = _plan(_zip_entries(archive), max_entries, max_bytes)
            elif path.name.lower().endswith((".tar.gz", ".tgz")):
                with tar_module.open(fileobj=stream, mode="r:gz", tarinfo=_bounded_tarinfo(max_entries)) as archive:
                    result = _plan(_tar_entries(archive), max_entries, max_bytes)
            else:
                raise ArchivePlanError("Expected a ZIP or tar.gz archive")
            if archive_identity(os.fstat(stream.fileno())) != identity:
                raise ArchivePlanError("Archive changed during review")
            return ArchivePlan(result.roots, result.entry_count, result.expanded_bytes, checksum, result.entries, identity)
    except (OSError, EOFError, tar_module.TarError, zipfile.BadZipFile, UnicodeError, NotImplementedError) as exc:
        raise ArchivePlanError("Unreadable or malformed archive") from exc
