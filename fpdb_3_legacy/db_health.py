"""Diagnose a SQLite database and recover what can be recovered, without touching the original (#969).

``diagnose`` writes a report that can be attached to an issue: the runtime (SQLite
version, source id, build options, whether it is affected by the documented WAL-reset
bug), where the file lives, the settings of a connection, and the result of the
integrity checks, localised to the damaged tables and indexes. It contains no hand
text, no player names and no absolute paths.

``recover`` writes a **new** database. The original is never modified, replaced or
deleted: every read is made from a working copy of its three files, and the result goes
to an output path that must not exist. How much it can do depends on what is damaged:

* ``index-only``: the tables are intact, so the indexes are rebuilt (``REINDEX``);
* ``derived-only``: only HudCache, CardsCache, PositionsCache, SessionsCache or
  TourneysCache is damaged. They can be rebuilt from the hand data, so the new database
  holds every other table and empty caches, to be refilled with "Rebuild Caches";
* ``persistent``: a table that cannot be rebuilt is damaged. Every row that can still be
  read is copied and the rows that cannot are counted. The result is **partial** and says so.

A database is reported ``complete`` only when its integrity check passes **and** every
persistent table has the same row count and rowid fingerprint as the source. An
``integrity_check`` of ``ok`` alone proves nothing about what was lost.

Command line (stdlib only, no Qt)::

    python -m fpdb_3_legacy.db_health diagnose DB [--json FILE] [--quick]
    python -m fpdb_3_legacy.db_health recover  DB OUT [--yes]

Run the CLI with fpdb and the HUD closed: its offline working copy reflects the files as they are.
The GUI takes a consistent SQLite backup so its check remains safe while writers are active.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import logging
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("fpdb.db_health")  # stdlib only: this module runs where fpdb's GUI packages are not installed


def _sql(*parts: str) -> str:
    """Join statement fragments; every name in them went through ``_quote`` first."""
    return "".join(parts)


# Tables that are projections of the hand data and can be rebuilt by "Rebuild Caches".
# Everything else, including tables this list has never heard of, is treated as holding data
# that cannot be reconstructed.
DERIVED_TABLES = frozenset({"HudCache", "CardsCache", "PositionsCache", "SessionsCache", "TourneysCache"})

SYNC_CLIENT_MARKERS = {
    "icloud": ("mobile documents", "icloud drive", "iclouddrive"),
    "dropbox": ("dropbox",),
    "onedrive": ("onedrive",),
    "google-drive": ("google drive", "googledrive", "my drive"),
    "box": ("box sync", "box drive"),
    "pcloud": ("pcloud drive",),
}
BUSY_TIMEOUT_S = 30
ROWID_WINDOW = 1000

# WAL-reset bug, from the SQLite documentation (wal.html, section "The WAL-Reset Bug"):
# present from 3.7.0 through 3.51.2, fixed in 3.51.3 and later, with backports in 3.44.6 and
# 3.50.7. A distribution may have backported it elsewhere, so "affected" means "unless the
# vendor says otherwise".
WAL_RESET_FIXED_FROM = (3, 51, 3)
WAL_RESET_BACKPORTS = ((3, 44, 6), (3, 50, 7))


class RecoveryError(Exception):
    """A recovery could not be started or finished; the original database is untouched."""


class DiagnosisCancelled(Exception):
    """A read-only check was cancelled by the caller."""


# --- runtime and environment -----------------------------------------------------------


def wal_reset_status(version: tuple[int, ...]) -> str:
    """``fixed``, or ``affected-unless-backported`` for a SQLite library version."""
    if version >= WAL_RESET_FIXED_FROM:
        return "fixed"
    for backport in WAL_RESET_BACKPORTS:
        if version[:2] == backport[:2] and version >= backport:
            return "fixed"
    return "affected-unless-backported"


def runtime_report() -> dict[str, Any]:
    connection = sqlite3.connect(":memory:")
    try:
        source_id = connection.execute("SELECT sqlite_source_id()").fetchone()[0]
        options = [row[0] for row in connection.execute("PRAGMA compile_options")]
    finally:
        connection.close()
    fpdb_version: str | None
    try:
        from fpdb_3_legacy import __version__ as fpdb_version  # noqa: PLC0415 - optional, keeps the module light
    except ImportError:
        fpdb_version = None
    return {
        "fpdb_version": fpdb_version,
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
        "sqlite_version": sqlite3.sqlite_version,
        "sqlite_source_id": source_id,
        "sqlite_compile_options": options,
        "wal_reset_bug": wal_reset_status(tuple(sqlite3.sqlite_version_info)),
    }


def path_category(db_path: str | Path) -> dict[str, Any]:
    """Where the database lives, from evidence rather than from a drive letter.

    Names a sync client when the path runs through one of its folders, asks Windows for the
    drive type, and otherwise says ``unknown``: SQLite's WAL mode needs a local filesystem,
    and a mount's type is not something the standard library can read on every system.
    """
    text = str(db_path)
    lowered = text.lower().replace("\\", "/")
    evidence: list[str] = []
    category = "unknown"
    if lowered.startswith("//"):
        category, evidence = "network", ["UNC path"]
    for client, markers in SYNC_CLIENT_MARKERS.items():
        if any(f"/{marker}" in lowered or lowered.startswith(marker) for marker in markers):
            category, evidence = f"sync-client:{client}", [f"path runs through a {client} folder"]
            break
    if os.name == "nt" and category == "unknown":
        drive_type = _windows_drive_type(text)
        if drive_type is not None:
            category, evidence = drive_type, ["GetDriveTypeW"]
    wal_supported = True if category == "fixed" else (False if category != "unknown" else None)
    return {"category": category, "evidence": evidence, "wal_supported": wal_supported}


def _windows_drive_type(path: str) -> str | None:
    try:
        import ctypes  # noqa: PLC0415 - Windows only

        root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
        kind = ctypes.windll.kernel32.GetDriveTypeW(root)  # type: ignore[attr-defined]
    except (ImportError, AttributeError, OSError):
        return None
    return {2: "removable", 3: "fixed", 4: "network", 5: "optical", 6: "ram-disk"}.get(kind)


def file_facts(db_path: Path) -> dict[str, Any]:
    def size(path: Path) -> int | None:
        return path.stat().st_size if path.exists() else None

    facts: dict[str, Any] = {
        "db_bytes": size(db_path),
        "wal_bytes": size(Path(str(db_path) + "-wal")),
        "shm_bytes": size(Path(str(db_path) + "-shm")),
    }
    with contextlib.suppress(OSError):
        facts["free_bytes"] = shutil.disk_usage(db_path.parent).free
        facts["age_days"] = round((time.time() - db_path.stat().st_ctime) / 86400, 1)
    return facts


_SETTINGS = {
    "journal_mode": "PRAGMA journal_mode",
    "synchronous": "PRAGMA synchronous",
    "busy_timeout": "PRAGMA busy_timeout",
    "wal_autocheckpoint": "PRAGMA wal_autocheckpoint",
    "page_size": "PRAGMA page_size",
    "page_count": "PRAGMA page_count",
    "freelist_count": "PRAGMA freelist_count",
    "foreign_keys": "PRAGMA foreign_keys",
    "cache_size": "PRAGMA cache_size",
    "user_version": "PRAGMA user_version",
}


def connection_settings(connection: sqlite3.Connection) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, query in _SETTINGS.items():
        try:
            result[name] = connection.execute(query).fetchone()[0]
        except sqlite3.Error as error:
            result[name] = f"unreadable: {error}"
    return result


# --- working copy and checks -----------------------------------------------------------


def _family(db_path: Path) -> list[Path]:
    return [p for p in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")) if p.exists()]


def make_working_copy(
    db_path: Path,
    directory: Path,
    *,
    consistent_snapshot: bool = False,
    cancelled: threading.Event | None = None,
) -> Path:
    """Copy a closed database family, or take a consistent SQLite snapshot for a live database."""
    if not db_path.is_file():
        msg = f"No such database: {db_path}"
        raise RecoveryError(msg)
    needed = int(sum(p.stat().st_size for p in _family(db_path)) * 1.1)
    if shutil.disk_usage(directory).free < needed:
        msg = f"Not enough free space for a working copy: {needed} bytes needed"
        raise RecoveryError(msg)
    target = directory / db_path.name
    if consistent_snapshot:
        source = sqlite3.connect(db_path, timeout=BUSY_TIMEOUT_S)
        destination = sqlite3.connect(target)
        try:
            source.backup(
                destination,
                pages=128,
                progress=lambda _status, _remaining, _total: _raise_if_cancelled(cancelled),
                sleep=0.025,
            )
        finally:
            destination.close()
            source.close()
        _raise_if_cancelled(cancelled)
        return target

    for path in _family(db_path):
        copy = directory / path.name
        with path.open("rb") as source_file, copy.open("wb") as destination_file:
            while chunk := source_file.read(1024 * 1024):
                _raise_if_cancelled(cancelled)
                destination_file.write(chunk)
        shutil.copystat(path, copy)
    _raise_if_cancelled(cancelled)
    return target


def _raise_if_cancelled(cancelled: threading.Event | None) -> None:
    if cancelled is not None and cancelled.is_set():
        raise DiagnosisCancelled("Database check cancelled")


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _rows(connection: sqlite3.Connection, query: str) -> list[tuple]:
    return connection.execute(query).fetchall()  # nosemgrep


@dataclass
class Schema:
    tables: list[str] = field(default_factory=list)
    indexes: dict[str, str] = field(default_factory=dict)  # index name -> table
    sql: dict[str, str] = field(default_factory=dict)  # object name -> CREATE statement
    kind: dict[str, str] = field(default_factory=dict)  # object name -> table|index|view|trigger


def read_schema(connection: sqlite3.Connection) -> Schema:
    schema = Schema()
    for kind, name, table, sql in connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY rowid"
    ):
        schema.kind[name] = kind
        if sql:
            schema.sql[name] = sql
        if kind == "table" and not name.startswith("sqlite_"):
            schema.tables.append(name)
        elif kind == "index":
            schema.indexes[name] = table
    return schema


def _check_messages(
    connection: sqlite3.Connection, query: str, cancelled: threading.Event | None = None
) -> list[str]:
    """Rows of a check pragma, or the error that stopped it, as strings."""
    if cancelled is not None and cancelled.is_set():
        raise DiagnosisCancelled("Database check cancelled")
    try:
        rows = [str(r[0]) for r in connection.execute(query)]  # nosemgrep
    except sqlite3.Error as error:
        if cancelled is not None and cancelled.is_set():
            raise DiagnosisCancelled("Database check cancelled") from error
        return [f"the check could not finish: {error}"]
    return [] if rows == ["ok"] else rows


def _scans(connection: sqlite3.Connection, query: str, cancelled: threading.Event | None = None) -> bool:
    if cancelled is not None and cancelled.is_set():
        raise DiagnosisCancelled("Database check cancelled")
    try:
        connection.execute(query).fetchone()  # nosemgrep
    except sqlite3.Error as error:
        if cancelled is not None and cancelled.is_set():
            raise DiagnosisCancelled("Database check cancelled") from error
        return False
    return True


def _localise(
    connection: sqlite3.Connection, schema: Schema, cancelled: threading.Event | None = None
) -> list[dict[str, str]]:
    """Which tables and indexes are damaged, found by checking each one on its own."""
    damaged: list[dict[str, str]] = []
    for table in schema.tables:
        if cancelled is not None and cancelled.is_set():
            raise DiagnosisCancelled("Database check cancelled")
        quoted = _quote(table)
        if not _check_messages(connection, _sql("PRAGMA integrity_check(", quoted, ")"), cancelled):
            continue
        if not _scans(
            connection, _sql("SELECT count(*) FROM (SELECT * FROM ", quoted, " NOT INDEXED)"), cancelled
        ):
            damaged.append({"object": table, "kind": "table", "table": table})
            continue
        mine = [index for index, owner in schema.indexes.items() if owner == table]
        broken = [
            i
            for i in mine
            if not _scans(connection, _sql("SELECT count(*) FROM ", quoted, " INDEXED BY ", _quote(i)), cancelled)
        ]
        # The table reads, so the fault is in an index; when none fails to read it is out of step
        # with the table, and all of them are suspect.
        damaged.extend({"object": index, "kind": "index", "table": table} for index in (broken or mine))
    return damaged


def classify(damaged: list[dict[str, str]], *, schema_readable: bool = True) -> str:
    """``none``, ``index-only``, ``derived-only``, ``persistent`` or ``unknown``."""
    if not schema_readable:
        return "unknown"
    if not damaged:
        return "none"
    if any(d["kind"] == "table" and d["table"] not in DERIVED_TABLES for d in damaged):
        return "persistent"
    if any(d["kind"] == "table" for d in damaged):
        return "derived-only"
    return "index-only"


def integrity_report(
    connection: sqlite3.Connection, *, quick: bool = False, cancelled: threading.Event | None = None
) -> dict[str, Any]:
    report: dict[str, Any] = {}
    if cancelled is not None:
        connection.set_progress_handler(lambda: int(cancelled.is_set()), 1000)
    try:
        report["quick_check"] = _check_messages(connection, "PRAGMA quick_check", cancelled)[:20]
        if quick:
            report["integrity_check"] = None
            failing = bool(report["quick_check"])
        else:
            report["integrity_check"] = _check_messages(connection, "PRAGMA integrity_check", cancelled)[:20]
            failing = bool(report["integrity_check"]) or bool(report["quick_check"])
        try:
            schema = read_schema(connection)
            schema_readable = True
        except sqlite3.Error as error:
            if cancelled is not None and cancelled.is_set():
                raise DiagnosisCancelled("Database check cancelled") from error
            schema, schema_readable = Schema(), False
            report["schema_error"] = str(error)
        try:
            report["foreign_key_violations"] = len(connection.execute("PRAGMA foreign_key_check").fetchall())
        except sqlite3.Error as error:
            if cancelled is not None and cancelled.is_set():
                raise DiagnosisCancelled("Database check cancelled") from error
            report["foreign_key_violations"] = f"the check could not finish: {error}"
        damaged = _localise(connection, schema, cancelled) if failing and schema_readable else []
    finally:
        if cancelled is not None:
            connection.set_progress_handler(None, 0)
    report["ok"] = not failing
    report["damaged_objects"] = damaged
    report["scope"] = (
        "unknown" if failing and not damaged and schema_readable else classify(damaged, schema_readable=schema_readable)
    )
    if not failing:
        report["scope"] = "none"
    report["note"] = (
        "A check of one table (or `integrity_check` returning ok) does not certify the whole database; "
        "only the unrestricted integrity_check over every object does."
    )
    return report


def diagnose(
    db_path: str | Path,
    *,
    quick: bool = False,
    cancelled: threading.Event | None = None,
    consistent_snapshot: bool = False,
) -> dict[str, Any]:
    """Diagnose a copy; choose a SQLite snapshot when writers may be active."""
    source = Path(db_path)
    with tempfile.TemporaryDirectory(prefix="fpdb-health-") as scratch:
        copy = make_working_copy(
            source,
            Path(scratch),
            consistent_snapshot=consistent_snapshot,
            cancelled=cancelled,
        )
        connection = sqlite3.connect(copy, timeout=BUSY_TIMEOUT_S)
        try:
            _raise_if_cancelled(cancelled)
            report: dict[str, Any] = {
                "generated": datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="seconds"),
                "database": source.name,
                "copy_method": "sqlite-backup" if consistent_snapshot else "offline-file-copy",
                "runtime": runtime_report(),
                "location": path_category(source),
                "files": file_facts(source),
                "connection": connection_settings(connection),
                "integrity": integrity_report(connection, quick=quick, cancelled=cancelled),
            }
            if cancelled is not None:
                connection.set_progress_handler(lambda: int(cancelled.is_set()), 1000)
            try:
                _raise_if_cancelled(cancelled)
                report["hand_count"] = _count(connection, "SELECT count(*) FROM Hands")
                _raise_if_cancelled(cancelled)
                report["schema_version"] = _count(connection, "SELECT version FROM Settings")
                _raise_if_cancelled(cancelled)
            finally:
                if cancelled is not None:
                    connection.set_progress_handler(None, 0)
        finally:
            connection.close()
    return report


def _count(connection: sqlite3.Connection, query: str) -> int | str:
    try:
        row = connection.execute(query).fetchone()  # nosemgrep
        return int(row[0]) if row else "no row"
    except sqlite3.Error as error:
        return f"unreadable: {error}"


# --- recovery --------------------------------------------------------------------------


@dataclass
class TableOutcome:  # pylint: disable=too-many-instance-attributes
    table: str
    derived: bool
    source_rows: int | str
    copied_rows: int = 0
    lost_rows: int = 0
    unreadable_rowids: int = 0  # rowids a damaged page hides: an upper bound of the rows lost
    unreadable: bool = False
    matches_source: bool = False


def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute("SELECT name FROM pragma_table_info(?)", (table,)).fetchall()
    return [r[0] for r in rows]


def _fingerprint(
    connection: sqlite3.Connection, schema_name: str, table: str, *, rowid: bool
) -> tuple[int, int] | None:
    target = schema_name + "." + _quote(table)
    query = _sql("SELECT count(*), ", "coalesce(sum(rowid), 0)" if rowid else "0", " FROM ", target)
    try:
        row = connection.execute(query).fetchone()  # nosemgrep
    except sqlite3.Error:
        return None
    return int(row[0]), int(row[1])


def _copy_window(connection: sqlite3.Connection, statement: str, low: int, high: int, lost: list[int]) -> int:
    """Copy the rows with ``low <= rowid <= high``; split the window around rows that cannot be read."""
    try:
        cursor = connection.execute(statement, (low, high))  # nosemgrep
    except sqlite3.Error:
        if low == high:
            lost.append(low)
            return 0
        middle = (low + high) // 2
        return _copy_window(connection, statement, low, middle, lost) + _copy_window(
            connection, statement, middle + 1, high, lost
        )
    return cursor.rowcount


def _copy_table(connection: sqlite3.Connection, table: str, schema_sql: str, indexes: list[str]) -> TableOutcome:
    """Copy one table from the attached ``old`` database into ``main``, keeping every id."""
    columns = ", ".join(_quote(c) for c in _columns(connection, table))
    old = "old." + _quote(table)
    new = "main." + _quote(table)
    has_rowid = "WITHOUT ROWID" not in schema_sql.upper()
    outcome = TableOutcome(table, table in DERIVED_TABLES, source_rows="unreadable")
    source_fp = _fingerprint(connection, "old", table, rowid=has_rowid)
    if source_fp is not None:
        outcome.source_rows = source_fp[0]
    if table in DERIVED_TABLES:
        outcome.matches_source = True  # left empty on purpose: it is rebuilt, not recovered
        return outcome
    whole = _sql("INSERT INTO ", new, " (", columns, ") SELECT ", columns, " FROM ", old)
    try:
        connection.execute(whole)  # nosemgrep
        connection.commit()
    except sqlite3.Error:
        connection.rollback()
        if not has_rowid:
            outcome.unreadable = True
        else:
            _salvage_by_rowid(connection, table, columns, old, new, outcome, indexes)
    outcome.copied_rows = connection.execute(_sql("SELECT count(*) FROM ", new)).fetchone()[0]  # nosemgrep
    copied_fp = _fingerprint(connection, "main", table, rowid=has_rowid)
    outcome.matches_source = source_fp is not None and source_fp == copied_fp and not outcome.unreadable
    if isinstance(outcome.source_rows, int):
        outcome.lost_rows = max(0, outcome.source_rows - outcome.copied_rows)
    return outcome


def _rowid_bounds(connection: sqlite3.Connection, table: str, old: str, indexes: list[str]) -> tuple[int, int] | None:
    """Lowest and highest rowid of a table, even when the table's own pages cannot be walked end to end.

    ``min``/``max`` read the first and last leaf, which may be the damaged ones. Then the
    AUTOINCREMENT counter is an upper bound, and any index of the table that still reads knows
    every rowid too (an index entry ends with it).
    """
    with contextlib.suppress(sqlite3.Error):
        # Asked one at a time, each reads a single end of the tree: together SQLite may scan it all.
        low = connection.execute(_sql("SELECT min(rowid) FROM ", old)).fetchone()[0]  # nosemgrep
        high = connection.execute(_sql("SELECT max(rowid) FROM ", old)).fetchone()[0]  # nosemgrep
        return (low, high) if low is not None else None
    with contextlib.suppress(sqlite3.Error):
        row = connection.execute("SELECT seq FROM old.sqlite_sequence WHERE name = ?", (table,)).fetchone()
        if row:
            return 1, int(row[0])
    for index in indexes:
        with contextlib.suppress(sqlite3.Error):
            source = _sql(old, " INDEXED BY ", _quote(index))
            low = connection.execute(_sql("SELECT min(rowid) FROM ", source)).fetchone()[0]  # nosemgrep
            high = connection.execute(_sql("SELECT max(rowid) FROM ", source)).fetchone()[0]  # nosemgrep
            return (low, high) if low is not None else None
    return None


def _salvage_by_rowid(
    connection: sqlite3.Connection,
    table: str,
    columns: str,
    old: str,
    new: str,
    outcome: TableOutcome,
    indexes: list[str],
) -> None:
    bounds = _rowid_bounds(connection, table, old, indexes)
    if bounds is None:
        outcome.unreadable = True
        return
    low, high = bounds
    statement = _sql(
        "INSERT OR IGNORE INTO ",
        new,
        " (",
        columns,
        ") SELECT ",
        columns,
        " FROM ",
        old,
        " WHERE rowid BETWEEN ? AND ?",
    )
    lost: list[int] = []
    start = low
    while start <= high:
        _copy_window(connection, statement, start, min(start + ROWID_WINDOW - 1, high), lost)
        start += ROWID_WINDOW
    connection.commit()
    outcome.unreadable_rowids = len(lost)
    if lost:
        log.warning("%s: %d rowids could not be read", table, len(lost))


def _build_new_database(copy: Path, out: Path, schema: Schema) -> list[TableOutcome]:
    """The schema of the source, its readable data, then its indexes: a new, clean file."""
    # Autocommit: every statement is its own transaction, so a read that hits a damaged page
    # abandons that statement alone and leaves what was already copied in place.
    connection = sqlite3.connect(out, timeout=BUSY_TIMEOUT_S, isolation_level=None)
    outcomes: list[TableOutcome] = []
    try:
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("ATTACH DATABASE ? AS old", (str(copy),))
        for table in schema.tables:
            connection.execute(schema.sql[table])  # nosemgrep
        for table in schema.tables:
            outcomes.append(
                _copy_table(
                    connection, table, schema.sql[table], [i for i, owner in schema.indexes.items() if owner == table]
                )
            )
        _copy_sequences(connection)
        for name, sql in schema.sql.items():
            if schema.kind[name] in {"index", "view", "trigger"} and not name.startswith("sqlite_"):
                connection.execute(sql)  # nosemgrep
        for pragma in ("user_version", "application_id"):
            with contextlib.suppress(sqlite3.Error):
                value = connection.execute(_sql("PRAGMA old.", pragma)).fetchone()[0]  # nosemgrep
                connection.execute(_sql("PRAGMA main.", pragma, "=", str(int(value))))  # nosemgrep
        connection.commit()
        connection.execute("DETACH DATABASE old")
    finally:
        connection.close()
    return outcomes


def _copy_sequences(connection: sqlite3.Connection) -> None:
    try:
        connection.execute(
            "INSERT OR REPLACE INTO main.sqlite_sequence (name, seq) SELECT name, seq FROM old.sqlite_sequence"
        )
        connection.commit()
    except sqlite3.Error:
        connection.rollback()  # no AUTOINCREMENT tables, or the sequence table could not be read


def _repair_indexes(copy: Path, out: Path, damaged: list[dict[str, str]]) -> bool:
    """REINDEX the damaged indexes on the working copy, then write a clean file. False when it did not work."""
    connection = sqlite3.connect(copy, timeout=BUSY_TIMEOUT_S)
    try:
        for entry in damaged:
            connection.execute("REINDEX " + _quote(entry["object"]))  # nosemgrep
        connection.commit()
        if _check_messages(connection, "PRAGMA integrity_check"):
            return False
        target = sqlite3.connect(out)
        try:
            connection.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
        finally:
            target.close()
    except sqlite3.Error:
        return False
    finally:
        connection.close()
    return True


def recover(db_path: str | Path, out_path: str | Path, *, quick: bool = False) -> dict[str, Any]:
    """Write a new database from what is readable in ``db_path``; returns the recovery report.

    Raises ``RecoveryError`` if ``out_path`` exists or the source cannot be copied. A damaged
    source is not an error: it is the reason this exists, and the report says what was lost.
    """
    source, out = Path(db_path), Path(out_path)
    if out.resolve() == source.resolve():
        msg = "The output may not be the database being recovered"
        raise RecoveryError(msg)
    if out.exists():
        msg = f"{out} already exists: choose a new output path, nothing is overwritten"
        raise RecoveryError(msg)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fpdb-recover-", dir=out.parent) as scratch:
        copy = make_working_copy(source, Path(scratch))
        probe = sqlite3.connect(copy, timeout=BUSY_TIMEOUT_S)
        try:
            integrity = integrity_report(probe, quick=quick)
            try:
                schema = read_schema(probe)
            except sqlite3.Error as error:
                schema = None
                integrity["schema_error"] = str(error)
        finally:
            probe.close()
        report: dict[str, Any] = {
            "generated": datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="seconds"),
            "database": source.name,
            "output": out.name,
            "scope": integrity["scope"],
            "damaged_objects": integrity["damaged_objects"],
            "original_modified": False,
        }
        if integrity["scope"] == "none":
            report.update(status="nothing-to-recover", written=False)
            return report
        if schema is None or not schema.tables:
            report.update(
                status="failed",
                written=False,
                reason="the schema of the database cannot be read, so nothing can be copied from it; "
                "restore a verified backup, or try the sqlite3 shell's .recover on the copy",
            )
            return report
        # Built inside the scratch folder (unique, removed on exit), so no existing file of the user
        # can be taken for a leftover and overwritten, then moved to its place once finished.
        temporary = Path(scratch) / "recovered.db"
        _finish_recovery(copy, temporary, schema, integrity, report)
        os.replace(temporary, out)
    report["written"] = True
    return report


def _finish_recovery(
    copy: Path, temporary: Path, schema: Schema, integrity: dict[str, Any], report: dict[str, Any]
) -> None:
    damaged = integrity["damaged_objects"]
    if integrity["scope"] == "index-only" and _repair_indexes(copy, temporary, damaged):
        report["strategy"] = "reindex"
        outcomes: list[TableOutcome] = []
    else:
        with contextlib.suppress(OSError):
            temporary.unlink()
        report["strategy"] = "copy-readable-data"
        outcomes = _build_new_database(copy, temporary, schema)
    checks = sqlite3.connect(temporary)
    try:
        final = _check_messages(checks, "PRAGMA integrity_check")
        foreign = len(checks.execute("PRAGMA foreign_key_check").fetchall())
    finally:
        checks.close()
    report["new_database_integrity"] = final or "ok"
    report["foreign_key_violations"] = foreign
    report["tables"] = [vars(o) for o in outcomes]
    persistent_ok = all(o.matches_source for o in outcomes if not o.derived)
    cache_tables = [o.table for o in outcomes if o.derived]
    report["needs_cache_rebuild"] = bool(cache_tables)
    report["empty_cache_tables"] = cache_tables
    if report["strategy"] == "reindex":
        report["status"] = "complete" if not final else "partial"
    else:
        report["status"] = "complete" if (not final and persistent_ok) else "partial"
    lost = sum(o.lost_rows for o in outcomes if not o.derived)
    report["unreadable_rowids"] = sum(o.unreadable_rowids for o in outcomes if not o.derived)
    unreadable = [o.table for o in outcomes if o.unreadable]
    report["lost_rows"] = lost
    report["unreadable_tables"] = unreadable
    report["caveat"] = (
        "Complete means: integrity_check passes and every non-derived table has the same row count and rowid "
        "fingerprint as the source. It does not mean the source was free of damage that these checks cannot see; "
        "compare the hand count with your hand histories."
        if report["status"] == "complete"
        else "PARTIAL: rows or tables could not be read and are missing from the new database. Prefer a verified "
        "backup plus re-importing the hand histories; use this file only to salvage what the backup lacks."
    )


# --- command line ----------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m fpdb_3_legacy.db_health", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    diag = commands.add_parser("diagnose", help="integrity and environment report (read-only)")
    diag.add_argument("database")
    diag.add_argument("--json", dest="json_out", help="write the report to this file")
    diag.add_argument("--quick", action="store_true", help="quick_check only")
    rec = commands.add_parser("recover", help="write a new database from what is readable")
    rec.add_argument("database")
    rec.add_argument("output")
    rec.add_argument("--quick", action="store_true")
    rec.add_argument("--yes", action="store_true", help="write the output file; without it only the diagnosis is shown")
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "diagnose":
            report = diagnose(arguments.database, quick=arguments.quick)
            text = json.dumps(report, indent=2, default=str)
            if arguments.json_out:
                Path(arguments.json_out).write_text(text, encoding="utf-8")
                print(f"Report written to {arguments.json_out}; scope of damage: {report['integrity']['scope']}")
            else:
                print(text)
            return 0 if report["integrity"]["ok"] else 2
        if not arguments.yes:
            report = diagnose(arguments.database, quick=arguments.quick)
            print(f"Scope of damage: {report['integrity']['scope']}. Re-run with --yes to write {arguments.output}.")
            return 0
        result = recover(arguments.database, arguments.output, quick=arguments.quick)
        report_path = Path(str(arguments.output) + ".report.json")
        if result.get("written"):
            report_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        print(f"{result['status']}: {result.get('caveat', result.get('reason', ''))}")
        return 0 if result["status"] in {"complete", "nothing-to-recover"} else 2
    except (RecoveryError, sqlite3.Error, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
