"""The daily verified backup of the SQLite database, made while fpdb runs (#969).

The copying and checking is :mod:`fpdb_3_legacy.db_backup`; this module only decides
when one is due and where it goes. No state file: the age of the newest backup on disk
is the record, so deleting the backups, or changing their folder, makes a new one due.
No Qt here, so the headless tests can hold it.
"""

from __future__ import annotations

import contextlib
import datetime
from pathlib import Path

from fpdb_3_legacy.db_backup import BackupResult, backup_database, backup_time, list_backups
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("auto_backup")

BACKUP_INTERVAL = datetime.timedelta(days=1)
DEFAULT_KEEP = 3
# A partial file this old belongs to a run that was killed with fpdb, not to one still writing.
STALE_PARTIAL_AGE = datetime.timedelta(days=1)


def backup_folder(db_path: str | Path, configured: str = "") -> Path:
    """The configured folder, or ``backups`` beside the database."""
    if configured.strip():
        return Path(configured.strip()).expanduser()
    return Path(db_path).parent / "backups"


def backup_due(db_path: str | Path, folder: Path, now: datetime.datetime | None = None) -> bool:
    """Whether the newest backup of this database is a day old, or there is none."""
    now = now or datetime.datetime.now(tz=datetime.UTC)
    backups = list_backups(folder, Path(db_path).stem) if folder.is_dir() else []
    times = [made for made in map(backup_time, backups) if made is not None]
    # One dated more than a day ahead was made while the clock was wrong. It says nothing about
    # today: counting it would mean waiting for that date, or backing up again at every check.
    usable = [made for made in times if made - now <= BACKUP_INTERVAL]
    return not usable or now - max(usable) >= BACKUP_INTERVAL


def remove_stale_partials(db_path: str | Path, folder: Path, now: datetime.datetime | None = None) -> None:
    """Delete half-written files left by a backup that fpdb was closed in the middle of."""
    limit = ((now or datetime.datetime.now(tz=datetime.UTC)) - STALE_PARTIAL_AGE).timestamp()
    for path in folder.glob(f".{Path(db_path).stem}-*.partial"):
        with contextlib.suppress(OSError):
            if path.stat().st_mtime < limit:
                path.unlink()
                log.info("Removed the unfinished backup %s", path.name)


def run_backup(
    db_path: str | Path, folder: Path, keep: int = DEFAULT_KEEP, *, force: bool = False
) -> BackupResult | None:
    """Back the database up when one is due, or now with ``force``. None when nothing was due.

    Raises ``BackupError``; a failed run leaves the earlier backups as they were.
    """
    if not force and not backup_due(db_path, folder):
        return None
    if folder.is_dir():
        remove_stale_partials(db_path, folder)
    return backup_database(db_path, folder, keep=keep)
