"""Tell a broken SQLite file from a bad hand history (#969).

The importer isolates a failing hand or file and carries on, which is right for a
parse error and wrong for a damaged database: every further write goes on into a
file that is already failing, and every source file it was meant to hold is moved
to the "failed" folder as if it were the file's fault.

``is_storage_fault`` is the one place that decides which errors mean the storage
itself cannot be trusted. ``preserve_database_files`` keeps the evidence: a
SQLite database in WAL mode is three files, and the ``-wal`` may hold committed
transactions that are not yet in the ``.db``, so a copy of the ``.db`` alone is
not a backup.
"""

from __future__ import annotations

import datetime
import shutil
import sqlite3
from pathlib import Path

from fpdb_3_legacy.Exceptions import FpdbDatabaseError
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("storage_faults")

# Primary result codes (the low byte of an extended code) after which the file or
# its disk cannot be trusted. SQLITE_BUSY and SQLITE_LOCKED are deliberately
# absent: a lock is waited out, it is not damage.
FATAL_PRIMARY_CODES = frozenset(
    {
        sqlite3.SQLITE_CORRUPT,
        sqlite3.SQLITE_NOTADB,
        sqlite3.SQLITE_IOERR,
        sqlite3.SQLITE_FULL,
        sqlite3.SQLITE_READONLY,
        sqlite3.SQLITE_CANTOPEN,
    },
)

# Python's sqlite3 only reports the code from 3.11; the text is the fallback.
_FATAL_MESSAGES = (
    "database disk image is malformed",
    "file is not a database",
    "disk i/o error",
    "database or disk is full",
    "attempt to write a readonly database",
    "unable to open database file",
)

_MAX_CHAIN = 8


class FpdbStorageFaultError(FpdbDatabaseError):
    """The database file or its disk failed: stop writing, keep what is there."""


def is_storage_fault(exc: BaseException | None) -> bool:
    """True when ``exc`` (or the error it was raised from) says the storage is damaged."""
    seen = 0
    while exc is not None and seen < _MAX_CHAIN:
        if isinstance(exc, FpdbStorageFaultError):
            return True
        if isinstance(exc, sqlite3.Error):
            code = getattr(exc, "sqlite_errorcode", None)
            if code is not None:
                if (code & 0xFF) in FATAL_PRIMARY_CODES:
                    return True
            elif any(text in str(exc).lower() for text in _FATAL_MESSAGES):
                return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def _wal_files(db_path: Path) -> list[Path]:
    """The database file and its write-ahead log and shared-memory companions, as they exist."""
    suffixes = ("", "-wal", "-shm")
    return [p for p in (Path(str(db_path) + s) for s in suffixes) if p.exists()]


def preserve_database_files(db_path: str | Path, reason: str = "fault") -> Path | None:
    """Copy ``db``, ``-wal`` and ``-shm`` together into a new folder beside the database.

    Nothing is moved, checkpointed or deleted. The first preserved copy is the
    valuable one (it holds the state at the first sign of damage), so nothing is
    copied again while a ``<name>.fault-*`` folder exists. Returns the folder, or
    ``None`` when nothing was copied (no file, a copy already kept, or not enough
    room: copying onto a full disk would only add a second failure).
    """
    if str(db_path) == ":memory:":
        return None
    source = Path(db_path)
    files = _wal_files(source)
    if not files:
        return None
    existing = sorted(source.parent.glob(f"{source.name}.fault-*"))
    if existing:
        log.info("Database files already preserved in %s; not copying again", existing[0])
        return None
    needed = sum(p.stat().st_size for p in files)
    try:
        free = shutil.disk_usage(source.parent).free
    except OSError:
        free = needed * 2
    if free < needed * 1.1:
        log.error(
            "Not enough free space to preserve %s (%d bytes needed, %d free). "
            "Copy the .db, -wal and -shm files together before any repair.",
            source,
            needed,
            free,
        )
        return None
    stamp = datetime.datetime.now(tz=datetime.UTC).strftime("%Y%m%d-%H%M%S")
    target = source.parent / f"{source.name}.fault-{stamp}"
    # Copied under another name and renamed once complete: a copy that stopped half way
    # (the failing disk again) must not count as the kept one and block every later try.
    partial = source.parent / f"{source.name}.partial-{stamp}"
    try:
        partial.mkdir()
        for path in files:
            shutil.copy2(path, partial / path.name)
        partial.rename(target)
    except OSError:
        log.exception("Could not preserve the database files of %s", source)
        shutil.rmtree(partial, ignore_errors=True)
        return None
    log.error("Database files preserved in %s (%s)", target, reason)
    return target
