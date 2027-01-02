# Room-scoped external identifiers

## Current storage

`Hands.siteHandNo` and `Tourneys.siteTourneyNo` are numeric. Internal `Hands.id`
and `Tourneys.id` are the targets of existing foreign keys. The site is reached
through `Gametypes` or `TourneyTypes`. The hand unique index also includes the
game type and, for public databases, the hero seat. `Database.isDuplicate`
uses the site and hand number, adding the hero seat for public databases.
PostgreSQL bulk preloading uses bigint arrays. See `sql_indexes.py`,
`sql_queries_game_types.py` and `Database.preload_duplicate_check`.

Tournament lookup and insertion use `sql_queries_tournament_persistence.py`.
Bookmarks retain the internal hand ID plus site and hand number and check all
three on read, as shown in `sql_queries_bookmarks.py`. Replay and reports also
expose the numeric value. Text export in `Hand.py` currently formats the stored
hand and tournament numbers. These paths need explicit compatibility work before
an opaque identifier can be enabled.

## Phenom hand IDs

The observed Phenom hand header contains exactly 12 lowercase hexadecimal digits.
The existing numeric representation fits in 48 bits and is reversible with a
fixed width. `phenom_hand_id.py` validates both directions. For example,
`0000000000ab` maps to 171 and back to the same token. This recovery applies
only when the source format is known to have that width. It does not establish
any encoding for tournament UUIDs. The converter continues to refuse tournament
imports before writing rows.

## Proposed migration

Prefer additive mapping tables for hands and tournaments over replacing numeric
columns. Each mapping would reference its own internal primary key and store the
site, format, documented scope, exact source token and a separately defined
comparison key. Preserve the raw token. Compare binary keys to avoid backend
collation differences. Define normalization only for a proven format. Reject
oversized or unsupported tokens explicitly. Never truncate or hash them into a
numeric ID. The hand lookup must preserve the public database hero-seat behavior.
Room aliases and any additional scope require documented evidence before assigning
the unique key. A hand and a tournament may share a token without colliding.

Adding typed columns directly to the root tables would simplify some reads, but
would require coordinated changes to existing numeric constraints, indexes and
bookmark checks. Neither approach may change internal IDs or foreign keys.

Stage the migration with nullable or absent mappings, then backfill in bounded
primary-key ranges only where a format proves a reversible conversion. Leave
unknown legacy tokens absent. Persist checkpoints, check conflicts before commit,
and retry a failed transaction from the last committed range. Keep legacy reads
available during rollout. Rollback must retain the mapping tables and new tokens
until a verified export exists. Do not enable UUID writes until lookup, import,
summary, export, replay and bookmark paths support them together.

Before rollout, compare query plans and timings on disposable SQLite, PostgreSQL,
MariaDB and MySQL 8.4 databases. Exercise concurrent duplicates, both orders of
hand and summary import, interrupted backfill, retry, rollback and foreign keys.
## Additive storage primitives

`external_identity_store.py` provides backend-specific DDL, exact binary key
lookup, binding and reverse lookup. It retains the original UTF-8 token and
rejects oversized values before SQL execution. Hand and tournament namespaces
are separate. The hand key includes the public hero seat when applicable.
Phenom hex comparison keys are lowercase. A source token and a comparison key
can each identify only one owner within their scope.
The caller owns transactions and must roll back and retry on a concurrent
uniqueness violation or retryable transaction conflict. MariaDB can report
error 1020 (record changed) or 1213 (deadlock) when two bindings race under
repeatable-read isolation. Retry from a fresh transaction, then verify the
owner with `bind` so conflicting ownership remains an error. New databases
create the tables with the root schema.
Existing databases install them through the bounded feature migration pass.
MySQL and MariaDB DDL commits implicitly, so installation runs outside import
transactions.

`backfill_phenom_hands` accepts at most 1,000 explicitly selected and verified
legacy rows per transaction. It is idempotent and uses the fixed-width codec.
Backfilled tokens are marked as derived in reverse lookups so exporters can
distinguish them from tokens observed in a source history.
The caller must establish the format and seat scope and checkpoint each committed
batch. Unknown legacy formats must remain unmapped.

The storage contract is tested on disposable SQLite, PostgreSQL, MariaDB and
MySQL databases. Set `FPDB_EXTERNAL_ID_ENGINES=postgresql,mariadb,mysql` to run
the server tests. Set `FPDB_EXTERNAL_ID_MYSQL_BINARY` to the MySQL 8.4 executable
when it is not on `PATH`. Use a short temporary directory for the server sockets.

Importer integration and automatic rollout remain follow-up work.
The legacy numeric columns still constrain root inserts. No opaque tournament
or hand import is enabled until those constraints, duplicate lookup, export,
bookmarks and migration checkpoints are integrated and verified together.
The SQLite store requires foreign keys to be enabled on its connection.

## Explicit Phenom backfill batches

`external_identity_migration.backfill_phenom_cash_batch` selects only the
verified Phenom 2-7 fixed-limit cash format. It checks the exact site name,
uses increasing internal hand IDs, and requires a valid hero seat for public
databases. The caller must establish the provenance of the legacy rows before
running it. The function never commits or modifies root hand records.

Start with `after_id=0` and a limit of at most 1,000. Persist the returned
`last_hand_id` in the same transaction as the mappings, then commit. Roll back
the entire batch on failure and retry from the last committed checkpoint.
Stop when `done` is true. Repeating a committed batch is safe. Invalid legacy
IDs and conflicting mappings fail explicitly. Keep mappings on rollback of
the application version. No tournament UUID import is enabled.

Tests cover interrupted batches, retry, scope and seat separation, and a real
synthetic FPDB import followed by replay, duplicate import and cache rebuild.
The disposable SQL tests use the same environment variables described above.
Automatic rollout remains future work.

## MySQL 8.4 verification

On macOS arm64 with Python 3.12.14, SQLite, PostgreSQL 16, MariaDB and
MySQL 8.4.13, the storage, Phenom backfill, read-only audit and checkpoint
suites passed on disposable databases at revision `2aa0c3739` (56 tests).
The tests cover schema installation and upgrade, exact identity and seat
separation, concurrent binding, rollback, bounded backfill, checkpoint
recovery and a synthetic FPDB import.
Use a short temporary directory on macOS to keep the MySQL socket path within
the operating system limit. These results do not certify native Phenom
tournament imports or production data migration.

## Explicit checkpointed execution

After verifying source provenance and taking a database backup, use a dedicated
idle writable connection with the mapping tables installed. Call
`install_phenom_checkpoint_table(store)` explicitly once. This DDL may commit
implicitly on MySQL and MariaDB and must never run inside an application
transaction. SQLite connections must have foreign keys enabled.

Call `advance_phenom_checkpoint(store, site_id=..., limit=..., public_db=...)`
to commit one batch and its checkpoint together. Repeat until `done` is true.
The checkpoint is locked during each batch, and the saved database mode must
match on subsequent calls. A failure rolls back the entire batch, including
the checkpoint. Retry transient database errors from a fresh transaction.
Invalid source IDs and ownership conflicts require investigation before retry.
The caller must supply the actual database mode and verify that the selected
legacy rows have the documented Phenom format.

The cursor follows increasing internal IDs. A server transaction can allocate
a lower ID and commit after a higher ID has been checkpointed. Consequently
`done` only means the current scan is exhausted. Stop imports and require a
complete read-only audit from ID zero on the stable database, with no issues,
before declaring the backfill complete. Investigate and repair any missing
mappings before rollout. New higher IDs can be processed by calling again.
Retain the
mapping and checkpoint tables during application rollback. No startup or import
path invokes these operations automatically.

## Read-only backfill verification

`audit_phenom_cash_batch` scans the same bounded range as the backfill without
writing mappings. It counts derived and observed mappings separately and reports
internal hand IDs with reason codes for missing mappings, conflicting owners or
source tokens, invalid legacy IDs, and invalid public hero seats. It does not
include source tokens in its report. Use the same verified site and public
database setting as the backfill, and advance with `last_hand_id` until `done`.
An audit with issues is incomplete and should be investigated before rollout.
Run against a stable database snapshot when comparing totals across batches.

## Lookup plans on populated tables

The scoped lookup test loads 2,048 hand and tournament identities per table,
updates planner statistics and checks the actual lookup query uses an index.
It runs against disposable SQLite, PostgreSQL, MariaDB and MySQL databases.
On macOS ARM64, SQLite, PostgreSQL 16.16, MariaDB 13.1.2 and MySQL 8.4.13
passed the four plan checks at revision `9a22b30f6`. The storage, migration
and audit suites also passed 48 tests on these engines.

```sh
FPDB_EXTERNAL_ID_ENGINES=postgresql,mariadb,mysql \
FPDB_EXTERNAL_ID_MYSQL_BINARY=/path/to/mysql/bin/mysqld \
python -m pytest -q -o addopts= tests/test_external_identity_store_1613.py \
  tests/test_phenom_identity_migration_1613.py tests/test_phenom_identity_audit_1613.py
```

The PostgreSQL and MariaDB executables must be on PATH. The plan check uses
synthetic tokens and does not measure production import throughput.

## Read-only ownership audit

`audit_external_ownership_batch` checks existing hand or tournament mappings
against the site of their owning game or tournament type. It reports internal
owner IDs and reason codes, without source tokens. Start with `after_owner_id=0`,
use the returned `last_owner_id` for the next batch, and stop at `done`.
The batch limit is 1–1,000 owners. Owners with more than 1,000 mappings are
reported for separate review. The first batch also reports the lowest invalid
nonpositive owner ID, if present. Use a stable snapshot for a complete audit.

The audit only reads existing mappings. It does not establish source provenance,
find unmapped roots, repair records, or enable opaque imports. Resolve reported
issues through a separately reviewed process before rollout.
