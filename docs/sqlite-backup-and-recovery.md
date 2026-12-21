# SQLite backups, restores and forensic copies (#969)

fpdb keeps its SQLite database in **WAL mode**. The data is in three files that
belong together:

| File | Holds |
| --- | --- |
| `fpdb.db` | the database proper |
| `fpdb.db-wal` | committed transactions not yet checkpointed into the `.db` |
| `fpdb.db-shm` | the index of the log (rebuilt by SQLite when missing) |

**Never copy `fpdb.db` alone while fpdb or the HUD is running, and never delete
the `-wal` or `-shm` as a "repair".** A lone `.db` can be missing recent commits,
or even its tables; a stale `-wal` next to a different `.db` corrupts it.

## Automatic backups

fpdb backs its SQLite database up once a day while it is open: it looks a minute
after startup, then every hour, and makes a backup when the newest one is a day old.
The copy is taken in the background while imports go on, and checked before it
is kept. **Database > Back Up Database Now** makes one at once;
**Database > Automatic Daily Backup** turns the daily one off.

Backups go to a `backups` folder beside the database, and the last three are kept.
Both can be changed on the `<general>` element of `HUD_config.xml`:

```xml
<general ... auto_backup="True" backup_dir="/path/to/another/disk" backup_keep="7">
```

Each backup is about the size of the database. A backup on the same disk protects
against a damaged file, not against a failed disk: point `backup_dir` elsewhere for
that. A failed backup shows a warning and leaves the earlier ones as they were.

## Backups from the command line

```bash
python -m fpdb_3_legacy.db_backup backup /path/to/fpdb.db /path/to/backups --keep 5
python -m fpdb_3_legacy.db_backup verify /path/to/backups/fpdb-20261209-101500-123456.db
```

A backup goes through SQLite's online backup API, so it is a consistent snapshot
taken while fpdb keeps writing. It is built under a temporary name, checked
(`integrity_check`, same tables as the source, schema version), and only then
renamed to `fpdb-<date>-<time>-<microseconds>.db` with a `.json` manifest holding
its SHA-256. An interrupted run or a full disk leaves the earlier backups untouched
and no partial file. `--keep N` removes the oldest backups of that database after a
successful run, never before. `--quick` swaps `integrity_check` for `quick_check`
on very large files.

## Restores

```bash
python -m fpdb_3_legacy.db_backup restore /path/to/backups/fpdb-....db /path/to/fpdb.db        # preflight only
python -m fpdb_3_legacy.db_backup restore /path/to/backups/fpdb-....db /path/to/fpdb.db --yes  # do it
```

Close fpdb and the HUD first. The preflight checks the backup against its
manifest, runs its integrity check, refuses a backup whose schema version is not this
fpdb's (fpdb cannot upgrade a database, so an older or newer one would be unusable), refuses when the database is open elsewhere (Python
3.12+; on 3.11 a database open elsewhere is only caught on Windows), and checks the
free space. The restore then copies the backup beside the target, verifies the copy,
moves the old `.db`, `-wal` and `-shm` **together** into
`fpdb.db.replaced-<timestamp>/`, and renames the copy into place. Nothing is
deleted; if any step fails the old database is moved back.

## A damaged database

1. Stop fpdb and the HUD.
2. Copy `fpdb.db`, `fpdb.db-wal` and `fpdb.db-shm` **together** to a safe place.
   (fpdb makes such a copy itself, in `fpdb.db.fault-<timestamp>/`, when it finds
   the database damaged.)
3. Work on the copy, or restore the latest verified backup and re-import the hand
   histories from the day of the backup on. Re-importing is safe: duplicates are
   detected by hand id.

## Where the database may live

WAL needs every process to be on the same machine and shared memory: **do not put
the database on a network share, and do not put it in a folder that a sync client
(iCloud Drive, Dropbox, OneDrive, Google Drive) is watching.** Those clients copy
and lock files while SQLite is writing them. Backups, on the other hand, are plain
files and are fine in a synced folder. The hand-history folder is a different path
and may be synced.

## Crash safety

Every connection fpdb opens uses WAL with `synchronous=NORMAL` (#436), or SQLite's
default `FULL` where none is set. In WAL mode `NORMAL` cannot corrupt the file on a
power cut; it can lose the last few committed transactions. The tests in
`tests/test_sqlite_connection_policy.py` keep `synchronous=OFF` out.

## SQLite runtime

The SQLite "WAL-reset bug" can corrupt a WAL database when two connections write
or checkpoint at the same instant. Per the SQLite documentation it affects 3.7.0
through 3.51.2 and is fixed in 3.51.3 and later, with backports in 3.44.6 and
3.50.7. A distribution may have backported it to another version, so the version
number alone does not prove a runtime affected. `python -c "import sqlite3;
print(sqlite3.sqlite_version, sqlite3.sqlite_version_info)"` shows the library a
build actually uses.

## Future statistical repairs (#1457)

Do not run a historical statistics repair against an existing database until its
recovery path has been tested on a disposable copy. A repair tool will need a
versioned rule definition, idempotent updates, and restartable recalculation with
a durable checkpoint. It must require a verified backup before the first write,
invalidate dependent HudCache and other derived caches, and record enough state
to resume or roll back after interruption. Recovery evidence should compare
source hand/player rows and annotations, tournament records, and rebuilt caches,
then run SQLite integrity checks before and after the operation.

The current tests exercise backup and restore with synthetic SQLite files. They
do not certify a native Windows packaged workflow or long-running, multi-table
endurance under interrupted writes; those checks remain required for #969.
