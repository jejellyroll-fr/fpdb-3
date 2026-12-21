"""Consistent, verified backups and safe restores of a SQLite database (#969).

fpdb keeps its SQLite database in WAL mode, so the data lives in three files:
the ``.db``, the ``-wal`` that holds committed transactions not yet checkpointed
into it, and the ``-shm`` index of the log. Copying the ``.db`` alone while the
application runs gives a file that is missing recent commits and, when copied
mid-checkpoint, one that is not even a valid database. Nothing in this module
copies a live file: a backup goes through SQLite's online backup API, which
reads a consistent snapshot while the application keeps writing.

A backup is built under a temporary name in the destination folder, verified
there, and only then renamed to its final name, so an interrupted run or a full
disk leaves the previous backups untouched and no half file that looks like one.
A restore never deletes anything: the database being replaced is set aside with
its ``-wal`` and ``-shm`` together, because a stale log next to a different
``.db`` is how a restore turns into corruption.

Command line (stdlib only, no Qt)::

    python -m fpdb_3_legacy.db_backup backup  FPDB.db BACKUP_DIR [--keep N] [--quick]
    python -m fpdb_3_legacy.db_backup verify  BACKUP.db
    python -m fpdb_3_legacy.db_backup restore BACKUP.db FPDB.db --yes
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("fpdb.db_backup")  # stdlib only: this module runs where fpdb's GUI packages are not installed

MANIFEST_SUFFIX = ".json"
BACKUP_PAGES_PER_STEP = 1000  # a step holds the read lock briefly, so the application keeps writing
BACKUP_SLEEP = 0.005
SPACE_MARGIN = 1.1
BUSY_TIMEOUT_S = 30.0
_STAMP = "%Y%m%d-%H%M%S"
# Backups carry microseconds, so names never repeat and sort in creation order even after pruning.
_NAME = re.compile(r"^(?P<stem>.+)-(?P<stamp>\d{8}-\d{6}-\d{6})\.db$")


class BackupError(Exception):
    """A backup could not be made or did not verify; nothing was published."""


class RestoreError(Exception):
    """A restore was refused or failed; the database being replaced is as it was."""


@dataclass
class BackupResult:
    """What a finished backup holds, as recorded in its manifest."""

    path: Path
    size: int
    sha256: str
    sqlite_version: str
    schema_version: int | None
    integrity: str
    pruned: list[Path] = field(default_factory=list)


@dataclass
class RestorePlan:
    """What a restore would do, from the preflight checks."""

    backup: Path
    target: Path
    schema_version: int | None


# --- helpers ---------------------------------------------------------------------------


def _sidecars(db_path: Path) -> list[Path]:
    return [Path(str(db_path) + suffix) for suffix in ("-wal", "-shm", "-journal")]


def _database_family(db_path: Path) -> list[Path]:
    """The database file and the sidecars that exist beside it."""
    return [p for p in [db_path, *_sidecars(db_path)] if p.exists()]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _fsync_file(path: Path) -> None:
    with path.open("r+b") as handle:  # Windows refuses to flush a handle opened read-only
        os.fsync(handle.fileno())


def _fsync_directory(path: Path) -> None:
    """Make a rename durable where the platform allows it (not on Windows)."""
    if os.name == "nt":
        return
    with contextlib.suppress(OSError):
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _schema_version(connection: sqlite3.Connection) -> int | None:
    try:
        row = connection.execute("SELECT version FROM Settings").fetchone()
    except sqlite3.Error:
        return None
    return int(row[0]) if row and row[0] is not None else None


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _integrity(connection: sqlite3.Connection, *, quick: bool) -> str:
    cursor = connection.execute("PRAGMA quick_check") if quick else connection.execute("PRAGMA integrity_check")
    rows = [r[0] for r in cursor]
    return "ok" if rows == ["ok"] else "; ".join(str(r) for r in rows[:5])


def _open_readonly(path: Path) -> sqlite3.Connection:
    """Open a finished database file read-only; the file is never written, nor its sidecars created."""
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True, timeout=BUSY_TIMEOUT_S)


def _free_space(directory: Path) -> int:
    return shutil.disk_usage(directory).free


def _family_size(db_path: Path) -> int:
    return sum(p.stat().st_size for p in _database_family(db_path))


def backup_name(stem: str, when: datetime.datetime, existing: set[str]) -> str:
    """``<stem>-YYYYmmdd-HHMMSS-ffffff.db``: unique and sortable by creation time."""
    while True:
        name = f"{stem}-{when.strftime(_STAMP)}-{when.microsecond:06d}.db"
        if name not in existing:
            return name
        when += datetime.timedelta(microseconds=1)


def list_backups(backup_dir: Path, stem: str) -> list[Path]:
    """Backups of ``stem`` in ``backup_dir``, oldest first. Only names this module writes are listed."""
    found = []
    for path in backup_dir.glob(f"{stem}-*.db"):
        match = _NAME.match(path.name)
        if match and match.group("stem") == stem:
            found.append((match.group("stamp"), path))
    return [p for _stamp, p in sorted(found)]


def backup_time(path: Path) -> datetime.datetime | None:
    """When a backup was made, from its name; None for a file this module did not name."""
    match = _NAME.match(path.name)
    if match is None:
        return None
    try:
        stamp = datetime.datetime.strptime(match.group("stamp"), f"{_STAMP}-%f")
    except ValueError:
        return None
    return stamp.replace(tzinfo=datetime.UTC)


def _remove_backup(path: Path) -> None:
    for candidate in (path, path.with_name(path.name + MANIFEST_SUFFIX)):
        with contextlib.suppress(FileNotFoundError):
            candidate.unlink()


# --- backup ----------------------------------------------------------------------------


def backup_database(
    db_path: str | Path,
    backup_dir: str | Path,
    *,
    keep: int = 5,
    quick: bool = False,
) -> BackupResult:
    """Snapshot ``db_path`` into ``backup_dir`` through SQLite's online backup API and verify it.

    ``keep`` is how many verified backups of this database stay; older ones are removed only
    after the new one is published, so a failed run never costs a previous backup.
    ``quick`` swaps the full ``integrity_check`` for ``quick_check``, for very large files.
    Raises ``BackupError`` and leaves ``backup_dir`` as it was on any failure.
    """
    source_path = Path(db_path)
    target_dir = Path(backup_dir)
    if keep < 1:
        msg = "keep must be at least 1: a backup run may not end with none"
        raise BackupError(msg)
    if not source_path.is_file():
        msg = f"No such database: {source_path}"
        raise BackupError(msg)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        msg = f"Cannot use {target_dir} for backups: {error}"
        raise BackupError(msg) from error
    needed = int(_family_size(source_path) * SPACE_MARGIN)
    free = _free_space(target_dir)
    if free < needed:
        msg = f"Not enough free space in {target_dir} for a backup: {needed} bytes needed, {free} free"
        raise BackupError(msg)

    when = datetime.datetime.now(tz=datetime.UTC)
    names = {p.name for p in target_dir.iterdir()}
    final = target_dir / backup_name(source_path.stem, when, names)
    temporary = target_dir / f".{final.name}.partial"
    manifest = final.with_name(final.name + MANIFEST_SUFFIX)
    manifest_tmp = manifest.with_name(f".{manifest.name}.partial")
    try:
        result = _build_backup(source_path, temporary, final, quick=quick)
        manifest_tmp.write_text(json.dumps(_manifest(result, source_path), indent=2), encoding="utf-8")
        _fsync_file(manifest_tmp)
        # The data file is published first: a manifest without a database is meaningless, a
        # database without a manifest is still a verified backup that verify() can check.
        os.replace(temporary, final)
        os.replace(manifest_tmp, manifest)
        _fsync_directory(target_dir)
    except BaseException as error:
        for leftover in (temporary, manifest_tmp):
            with contextlib.suppress(OSError):
                leftover.unlink()
        if isinstance(error, BackupError):
            raise
        if isinstance(error, Exception):
            msg = f"Backup of {source_path.name} failed: {error}"
            raise BackupError(msg) from error
        raise
    result.path = final
    result.pruned = _prune(target_dir, source_path.stem, keep, newest=final)
    log.info("Backup of %s verified and published as %s", source_path.name, final)
    return result


def _pin_snapshot(source: sqlite3.Connection) -> None:
    """Hold one read transaction for the whole copy of a WAL database.

    Without it, every commit made by another connection restarts the copy from the first
    page, so a backup taken during an auto-import never finishes. In WAL mode a reader
    does not block writers. Any other journal mode would, so there the copy stays unpinned.
    """
    if str(source.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
        return
    source.execute("BEGIN")
    source.execute("SELECT count(*) FROM sqlite_master").fetchone()  # the snapshot starts at the first read


def _build_backup(source_path: Path, temporary: Path, final: Path, *, quick: bool) -> BackupResult:
    source = sqlite3.connect(source_path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
    destination = sqlite3.connect(temporary)
    try:
        _pin_snapshot(source)
        source.backup(destination, pages=BACKUP_PAGES_PER_STEP, sleep=BACKUP_SLEEP)
        # A backup is one self-contained file: no log to keep beside it.
        destination.execute("PRAGMA journal_mode=DELETE")
        destination.commit()
        integrity = _integrity(destination, quick=quick)
        if integrity != "ok":
            msg = f"The backup of {source_path.name} failed its integrity check ({integrity}); nothing was published"
            raise BackupError(msg)
        if _tables(destination) != _tables(source):
            msg = "The backup does not hold the same tables as the source; nothing was published"
            raise BackupError(msg)
        version = _schema_version(destination)
    finally:
        destination.close()
        source.close()
    _fsync_file(temporary)
    return BackupResult(
        path=final,
        size=temporary.stat().st_size,
        sha256=_sha256(temporary),
        sqlite_version=sqlite3.sqlite_version,
        schema_version=version,
        integrity="ok",
    )


def _manifest(result: BackupResult, source_path: Path) -> dict[str, object]:
    return {
        "format": 1,
        "created": datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="seconds"),
        "source_name": source_path.name,
        "size": result.size,
        "sha256": result.sha256,
        "sqlite_version": result.sqlite_version,
        "schema_version": result.schema_version,
        "integrity": result.integrity,
    }


def _prune(backup_dir: Path, stem: str, keep: int, *, newest: Path) -> list[Path]:
    backups = [p for p in list_backups(backup_dir, stem) if p != newest]
    excess = backups[: max(0, len(backups) + 1 - keep)]
    for path in excess:
        _remove_backup(path)
    return excess


# --- verify ----------------------------------------------------------------------------


def verify_backup(backup_path: str | Path, *, quick: bool = False) -> BackupResult:
    """Check a backup file against its manifest (when it has one) and its own integrity.

    Raises ``BackupError`` when it is not a usable database.
    """
    path = Path(backup_path)
    if not path.is_file():
        msg = f"No such backup: {path}"
        raise BackupError(msg)
    manifest_path = path.with_name(path.name + MANIFEST_SUFFIX)
    digest = _sha256(path)
    if manifest_path.is_file():
        try:
            recorded = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            msg = f"The manifest of {path.name} is unreadable: {error}"
            raise BackupError(msg) from error
        if recorded.get("sha256") != digest:
            msg = f"{path.name} does not match its manifest: the file changed after it was verified"
            raise BackupError(msg)
    try:
        connection = _open_readonly(path)
    except sqlite3.Error as error:
        msg = f"{path.name} cannot be opened as a database: {error}"
        raise BackupError(msg) from error
    try:
        try:
            integrity = _integrity(connection, quick=quick)
            version = _schema_version(connection)
        except sqlite3.Error as error:
            msg = f"{path.name} is not a readable SQLite database: {error}"
            raise BackupError(msg) from error
    finally:
        connection.close()
    if integrity != "ok":
        msg = f"{path.name} failed its integrity check: {integrity}"
        raise BackupError(msg)
    return BackupResult(
        path=path,
        size=path.stat().st_size,
        sha256=digest,
        sqlite_version=sqlite3.sqlite_version,
        schema_version=version,
        integrity=integrity,
    )


# --- restore ---------------------------------------------------------------------------


def _current_schema_version() -> int:
    from fpdb_3_legacy.database_schema import DB_VERSION  # noqa: PLC0415 - heavy import, only needed here

    return DB_VERSION


def restore_preflight(
    backup_path: str | Path,
    db_path: str | Path,
    *,
    expected_version: int | None = None,
    quick: bool = False,
) -> RestorePlan:
    """Every check a restore makes before it touches anything. Raises ``RestoreError`` on a refusal."""
    backup = Path(backup_path)
    target = Path(db_path)
    try:
        verified = verify_backup(backup, quick=quick)
    except BackupError as error:
        raise RestoreError(str(error)) from error
    current = expected_version if expected_version is not None else _current_schema_version()
    version = verified.schema_version
    if version is None:
        msg = f"{backup.name} has no readable Settings table: it is not an fpdb database"
        raise RestoreError(msg)
    if version != current:
        # fpdb has no schema upgrade: it treats any other version as unusable and offers only to
        # recreate the tables, which deletes the imported hands. A restore must not produce that.
        relation = "newer than" if version > current else "older than"
        msg = (
            f"{backup.name} is schema version {version}, {relation} this fpdb ({current}), which cannot upgrade "
            "a database: use the fpdb release that made the backup, or re-import the hand histories"
        )
        raise RestoreError(msg)
    if backup.resolve() == target.resolve():
        msg = "The backup and the database to replace are the same file"
        raise RestoreError(msg)
    needed = int((verified.size + (_family_size(target) if target.exists() else 0)) * SPACE_MARGIN)
    free = _free_space(target.parent if target.parent.exists() else Path.cwd())
    if free < needed:
        msg = f"Not enough free space beside {target.name} to restore: {needed} bytes needed, {free} free"
        raise RestoreError(msg)
    if target.exists():
        _require_unused(target)
    return RestorePlan(backup=backup, target=target, schema_version=version)


def _require_unused(target: Path) -> None:
    """Refuse when another connection (fpdb, the HUD) still has the database open.

    In WAL mode every open connection holds a shared lock on the log's index, so asking for
    exclusive locking mode and reading fails with SQLITE_BUSY while anyone else is attached.
    Best effort: it cannot see a process that is about to open the file after the check.

    The last connection to close a WAL database checkpoints it and deletes its ``-wal``, which
    would change what a restore is about to set aside. ``SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE``
    (Python 3.12 and later) stops that, so the check is only made where it can be made without
    touching the files; on older Pythons it is skipped, and a database still open elsewhere is
    only caught on Windows, where the move below fails on an open file.
    """
    no_checkpoint = getattr(sqlite3, "SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE", None)
    if no_checkpoint is None:
        log.warning("Cannot check whether %s is in use on this Python; close fpdb and the HUD first", target.name)
        return
    probe = sqlite3.connect(target, timeout=0.2, isolation_level=None)
    try:
        probe.setconfig(no_checkpoint, True)  # type: ignore[attr-defined]  # Python 3.12+, checked above
        probe.execute("PRAGMA locking_mode=EXCLUSIVE")
        probe.execute("SELECT count(*) FROM sqlite_master").fetchone()
        probe.execute("BEGIN IMMEDIATE")
        probe.execute("ROLLBACK")
    except sqlite3.OperationalError as error:
        msg = f"{target.name} is in use ({error}): close fpdb and the HUD, then restore"
        raise RestoreError(msg) from error
    except sqlite3.DatabaseError as error:
        # Unreadable is the very reason to restore; the damaged file is kept aside anyway.
        log.warning("%s could not be locked for a restore: %s", target.name, error)
    finally:
        probe.close()


def restore_backup(
    backup_path: str | Path,
    db_path: str | Path,
    *,
    expected_version: int | None = None,
    quick: bool = False,
) -> Path | None:
    """Replace ``db_path`` with a verified backup. Returns the folder the old database was set aside in.

    The old ``.db``, ``-wal`` and ``-shm`` are moved together into ``<db>.replaced-<stamp>/``,
    never deleted, and moved back if anything fails before the restore is complete. Returns
    ``None`` when there was nothing to replace.
    """
    plan = restore_preflight(backup_path, db_path, expected_version=expected_version, quick=quick)
    target = plan.target
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = target.with_name(f".{target.name}.restore-{os.getpid()}.tmp")
    aside: Path | None = None
    moved: list[tuple[Path, Path]] = []
    try:
        shutil.copyfile(plan.backup, staged)
        _fsync_file(staged)
        copied = verify_backup(staged, quick=quick)
        if copied.sha256 != _sha256(plan.backup):
            msg = "The copy made for the restore differs from the backup"
            raise RestoreError(msg)
        family = _database_family(target)
        if family:
            now = datetime.datetime.now(tz=datetime.UTC)
            stamp = f"{now.strftime(_STAMP)}-{now.microsecond:06d}"
            aside = target.parent / f"{target.name}.replaced-{stamp}"
            aside.mkdir()
            for path in family:
                destination = aside / path.name
                shutil.move(str(path), str(destination))
                moved.append((path, destination))
        os.replace(staged, target)
        _fsync_directory(target.parent)
    except BaseException as error:
        with contextlib.suppress(OSError):
            staged.unlink()
        for original, destination in reversed(moved):
            with contextlib.suppress(OSError):
                shutil.move(str(destination), str(original))
        if aside is not None:
            with contextlib.suppress(OSError):
                aside.rmdir()
        if isinstance(error, RestoreError):
            raise
        if isinstance(error, Exception):
            msg = f"Restore of {plan.backup.name} failed, {target.name} is as it was: {error}"
            raise RestoreError(msg) from error
        raise
    log.info("Restored %s from %s; the previous database is in %s", target.name, plan.backup.name, aside)
    return aside


# --- command line ----------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m fpdb_3_legacy.db_backup", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="make a verified snapshot")
    backup.add_argument("database")
    backup.add_argument("backup_dir")
    backup.add_argument("--keep", type=int, default=5)
    backup.add_argument("--quick", action="store_true", help="quick_check instead of integrity_check")
    verify = commands.add_parser("verify", help="check a backup file")
    verify.add_argument("backup")
    verify.add_argument("--quick", action="store_true")
    restore = commands.add_parser("restore", help="replace a database with a verified backup")
    restore.add_argument("backup")
    restore.add_argument("database")
    restore.add_argument("--yes", action="store_true", help="confirm that the database will be replaced")
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "backup":
            result = backup_database(
                arguments.database, arguments.backup_dir, keep=arguments.keep, quick=arguments.quick
            )
            print(f"Backup verified: {result.path} ({result.size} bytes, sha256 {result.sha256[:12]}...)")
            for path in result.pruned:
                print(f"Removed old backup: {path}")
        elif arguments.command == "verify":
            result = verify_backup(arguments.backup, quick=arguments.quick)
            print(f"OK: {result.path} (schema {result.schema_version}, {result.size} bytes)")
        else:
            plan = restore_preflight(arguments.backup, arguments.database)
            if not arguments.yes:
                print(f"Preflight passed. Re-run with --yes to replace {plan.target} (it is kept aside, not deleted).")
                return 0
            aside = restore_backup(arguments.backup, arguments.database)
            print(f"Restored. The previous database is kept in {aside}" if aside else "Restored.")
    except (BackupError, RestoreError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
