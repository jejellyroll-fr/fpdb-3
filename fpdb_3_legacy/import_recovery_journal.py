"""Opt-in local metadata for reviewing rejected import records.

The journal never stores history text. Offsets and lengths refer to original
file bytes, including any delimiters chosen by the importing parser.
"""

from __future__ import annotations

import codecs
import hashlib
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, fields
from pathlib import Path

MAX_RECORD_BYTES = 1024 * 1024
MAX_RECORDS = 2000
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,95}\Z")
_KINDS = {"rejected", "partial"}


@dataclass(frozen=True)
class RecoveryRecord:  # pylint: disable=too-many-instance-attributes
    """Immutable metadata matching one journal row."""
    source: str
    namespace: str
    offset: int
    length: int
    source_digest: str
    record_digest: str
    encoding: str
    parser: str
    parser_version: str
    reason: str
    prior_status: str
    id: int | None = None


def _fingerprint(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _read_record(path: Path, offset: int, length: int):
    if offset < 0 or not 0 < length <= MAX_RECORD_BYTES or not path.is_file():
        raise ValueError("Invalid byte range")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        before = _fingerprint(os.fstat(stream.fileno()))
        if offset + length > before[2]:
            raise ValueError("Byte range exceeds source")
        prefix = stream.read(4)
        stream.seek(0)
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        stream.seek(offset)
        data = stream.read(length)
        after = _fingerprint(os.fstat(stream.fileno()))
    if before != after or after != _fingerprint(path.stat()) or len(data) != length:
        raise ValueError("Source changed during verification")
    return digest.hexdigest(), hashlib.sha256(data).hexdigest(), data, prefix


def _record_encoding(encoding, prefix):
    """Resolve BOM-dependent codecs against the original file, not a byte slice."""
    encoding = codecs.lookup(encoding).name
    if encoding == "utf-16":
        if prefix.startswith(codecs.BOM_UTF16_LE):
            return "utf-16-le"
        if prefix.startswith(codecs.BOM_UTF16_BE):
            return "utf-16-be"
        raise ValueError("UTF-16 source requires a byte order mark")
    if encoding == "utf-32":
        if prefix.startswith(codecs.BOM_UTF32_LE):
            return "utf-32-le"
        if prefix.startswith(codecs.BOM_UTF32_BE):
            return "utf-32-be"
        raise ValueError("UTF-32 source requires a byte order mark")
    return encoding


def capture_record(source, namespace, offset, length, encoding, parser, parser_version, reason, prior_status):
    """Capture metadata only when the parser has exact original byte boundaries."""
    if prior_status not in _KINDS or not all(
        isinstance(value, str) and _TOKEN.fullmatch(value)
        for value in (namespace, parser, parser_version, reason)
    ):
        raise ValueError("Invalid recovery metadata")
    path = Path(source).resolve(strict=True)
    source_digest, record_digest, data, prefix = _read_record(path, offset, length)
    encoding = _record_encoding(encoding, prefix)
    data.decode(encoding, errors="strict")
    return RecoveryRecord(str(path), namespace, offset, length, source_digest, record_digest,
                          encoding, parser, parser_version, reason, prior_status)


def verify_record(record: RecoveryRecord, candidates=()):
    """Return status, verified path and bytes. Candidates are explicitly supplied files."""
    found = False
    for path in dict.fromkeys((Path(record.source), *(Path(p) for p in candidates))):
        try:
            if not path.is_file():
                continue
            found = True
            source_digest, record_digest, data, _prefix = _read_record(path, record.offset, record.length)
            if source_digest == record.source_digest and record_digest == record.record_digest:
                status = "unchanged" if str(path.resolve()) == record.source else "relocated"
                return status, path, data
        except (OSError, ValueError):
            continue
    return ("modified" if found else "missing"), None, None


class RecoveryJournal:
    """One explicit profile directory. Disabled journals never touch the filesystem."""

    def __init__(self, profile_directory, *, enabled=False, limit=MAX_RECORDS):
        if not 1 <= limit <= MAX_RECORDS:
            raise ValueError("Invalid journal limit")
        self.path = Path(profile_directory) / "import-recovery.sqlite"
        self.enabled = enabled
        self.limit = limit

    def _connect(self, *, write=False):
        if not self.enabled:
            raise PermissionError("Recovery journal is disabled")
        if self.path.is_symlink():
            raise ValueError("Journal must not be a symbolic link")
        if write:
            if not self.path.parent.is_dir():
                raise ValueError("An existing profile directory is required")
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
            db = sqlite3.connect(self.path)
            db.execute("""CREATE TABLE IF NOT EXISTS records (
                id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, namespace TEXT NOT NULL,
                offset INTEGER NOT NULL, length INTEGER NOT NULL, source_digest TEXT NOT NULL,
                record_digest TEXT NOT NULL, encoding TEXT NOT NULL, parser TEXT NOT NULL,
                parser_version TEXT NOT NULL, reason TEXT NOT NULL, prior_status TEXT NOT NULL
            )""")
            return db
        return sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)

    def add(self, record: RecoveryRecord):
        if record.id is not None:
            raise ValueError("Record already has a journal ID")
        values = tuple(getattr(record, field.name) for field in fields(record) if field.name != "id")
        with closing(self._connect(write=True)) as db:
            with db:
                cursor = db.execute(
                    "INSERT INTO records (source, namespace, offset, length, source_digest, record_digest, "
                    "encoding, parser, parser_version, reason, prior_status) VALUES (?,?,?,?,?,?,?,?,?,?,?)", values
                )
                db.execute("DELETE FROM records WHERE id NOT IN (SELECT id FROM records ORDER BY id DESC LIMIT ?)",
                           (self.limit,))
                return cursor.lastrowid

    def records(self):
        if not self.enabled or not self.path.exists():
            return ()
        with closing(self._connect()) as db:
            rows = db.execute("SELECT source, namespace, offset, length, source_digest, record_digest, encoding, "
                              "parser, parser_version, reason, prior_status, id FROM records ORDER BY id DESC")
            return tuple(RecoveryRecord(*row) for row in rows)

    def clear(self):
        if not self.enabled:
            raise PermissionError("Recovery journal is disabled")
        if self.path.exists():
            with closing(self._connect(write=True)) as db:
                with db:
                    db.execute("DELETE FROM records")
