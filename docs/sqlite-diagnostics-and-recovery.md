# Diagnosing and recovering a damaged SQLite database (#969)

Close fpdb and the HUD first. Both commands read the database through a **copy** of its
`.db`, `-wal` and `-shm` files and never modify the original.

## From the fpdb window

Choose **Database > Check Database Health…** for the active SQLite database. A quick check
runs SQLite's `quick_check`; a full integrity check scans the database and localises damage
when it finds a problem. The scan runs on a worker thread, and **Cancel** interrupts the
SQLite scan without changing the database. **Export report…** saves the privacy-safe JSON
diagnostic described below. The full check can take several minutes on a large database.

This window does not repair or replace a database. Use the command-line recovery below to
write a separate recovery candidate, or restore a verified backup as described in
`sqlite-backup-and-recovery.md`.

## Diagnose

```bash
python -m fpdb_3_legacy.db_health diagnose /path/to/fpdb.db --json report.json
```

The report can be attached to an issue. It holds the fpdb, Python and SQLite versions,
the SQLite source id and build options, whether the SQLite library is affected by the
documented WAL-reset bug, the kind of location the file lives in (a sync-client folder, a
network share, or unknown), file sizes and free space, the settings of a connection
(`journal_mode`, `synchronous`, `busy_timeout`, ...), and the integrity checks. It holds no hand
text, no player names and no absolute paths. The exit code is 0 for a healthy database, 2 when
the checks fail.

The integrity result is localised to the damaged tables and indexes and sorted into a **scope**:

| Scope | Meaning | What recovery does |
| --- | --- | --- |
| `none` | all checks pass | nothing to do |
| `index-only` | tables read fine, an index is damaged or out of step | `REINDEX`; if that is not possible, a new file with fresh indexes |
| `derived-only` | only HudCache, CardsCache, PositionsCache, SessionsCache or TourneysCache is damaged | new file with every other table and **empty caches**; run "Rebuild Caches" afterwards |
| `persistent` | a table that cannot be rebuilt (Hands, HandsPlayers, Players, Settings, ...) is damaged | copies every row that can still be read, counts the others; the result is **partial** |
| `unknown` | the schema itself cannot be read | nothing can be copied; restore a verified backup |

A check of one table, or an `integrity_check` of `ok`, does not certify the whole database.

## Recover

```bash
python -m fpdb_3_legacy.db_health recover /path/to/fpdb.db /path/to/recovered.db          # diagnosis only
python -m fpdb_3_legacy.db_health recover /path/to/fpdb.db /path/to/recovered.db --yes    # write the new file
```

The output path must not exist; nothing is overwritten. A `recovered.db.report.json` lists, for
every table, the rows in the source and in the new database. A recovery is `complete` only when the
new database passes `integrity_check` **and** every persistent table has the same row count and
rowid fingerprint as the source; otherwise it is `partial` and the report says what is missing. The
original database is never replaced: to use the recovered file, move it into place yourself, with the
`.db`, `-wal` and `-shm` of the old one kept together.

Even a `complete` result only proves what these checks can see. Compare the hand count with your hand
histories. When you have a verified backup (see `sqlite-backup-and-recovery.md`), prefer restoring it
and re-importing the hand histories from the day of the backup on; a `partial` file is for salvaging
what the backup lacks.

## Beyond this tool

For damage to the schema page or to many persistent pages, SQLite's own `.recover` command in the
`sqlite3` shell salvages into a new database. It is best effort, may resurrect deleted rows and cannot
tell you what it lost: treat its output like a `partial` recovery.
