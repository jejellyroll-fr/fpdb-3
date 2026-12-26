# Wave 9 database parity

## Scope and reproduction

`tools/wave9_database_parity.py` runs repository PokerStars five-card draw and
2-7 triple-draw fixtures with synthetic hand numbers in disposable databases.
It copies the example configuration into the temporary directory and overrides
all database parameters. No existing database service or user configuration is
used. Each server is a child process with its own data directory and random
port. PostgreSQL binds to loopback with a random password and SCRAM.
MariaDB uses local socket authentication for administration. MySQL sets
a random admin password during initialization. PostgreSQL and MySQL
require a POSIX host with `/dev/stdin` for the disposable server tests.
Each initializer receives its credential through a private stdin pipe.
The harness discards initializer output because MySQL also prints a
temporary password. It never uses an on-disk password or SQL script
as a fallback. Both grant a temporary account
access only to a generated database on loopback and restrict server file
operations to a private folder. Child servers receive a restricted environment and private home. The script stops only the processes it started.

```sh
python tools/wave9_database_parity.py --engines sqlite postgresql --boundaries
python tools/wave9_database_parity.py --engines mariadb --boundaries
python tools/wave9_database_parity.py --engines mysql --boundaries --mysql-binary /path/to/mysql-8.4/bin/mysqld
```

PostgreSQL requires `initdb` and `postgres` on `PATH`, plus `psycopg`.
MariaDB requires `mariadbd`, `mariadb-install-db` and `pymysql`.
MySQL requires a genuine 8.4 `mysqld` and `pymysql`. The version check rejects
MariaDB for the MySQL run. Run each server with a non-root local account.

## Integration results for #1667

| Engine | Driver | Local result |
| --- | --- | --- |
| SQLite 3.55.0 | Python sqlite3 3.12.16 | 70-row reference and all five boundaries passed |
| PostgreSQL 17.12 | psycopg 3.3.11 | Same results including committed edit and restoration |
| MariaDB 11.8.9 | PyMySQL | Unverified locally, Unix sockets unavailable |
| MySQL 8.4.13 | PyMySQL | Unverified locally, Unix sockets unavailable |

The two successful runs with `--boundaries` produced the same digest
`dca4dd1f9534f779b466eec785cf405aa75a4227cbf65258c24aae4770da3cfe`.
The historical four-engine results on revision
`0e0c89e63aa10e080cc2cc60ab806a1fbecea2f1` remain in the
[original report](https://github.com/jejellyroll-fr/fpdb-3/blob/4b207923d7737db8d8f94e77fff5e8ea966fba57/docs/mixed-games-1500-wave9-database-parity.md).
They apply only to that earlier revision. Issue #1566 remains open.

The optional boundary run extends the two-hand fixture with distinct 2-7
hands. It checks full report equality for individual, forced batch and
automatic loading. Each measured request starts with a cold game cache.
The script prints the driver version, SQL commands, successful batch reads
and complete report digests. Any unexpected fallback fails the run.

| 2-7 hands | Individual SELECTs | Forced batch | Automatic |
| ---: | ---: | ---: | ---: |
| 39 | 313 | 9 | 313 |
| 40 | 321 | 9 | 9 |
| 127 | 1017 | 9 | 9 |
| 128 | 1025 | 9 | 9 |
| 129 | 1033 | 17 | 17 |

At 129 hands PostgreSQL also executed 16 savepoints and 16 releases for
each batched request. The test edits one action in the final partial batch,
checks that only the affected hand is rejected, restores the row and
requires the original report again. The standalone benchmark in #1565 uses
a different fixture population and rule profile.

## Checks

The harness recreates a fresh schema, simulates and repeats an additive
migration, imports the fixtures incrementally, reimports them and rebuilds
the HUD cache. It compares rates, decision ledgers, matrix counts and coverage
after each operation. The filtered player report is compared with the
individual loader, and its ledger is reconciled to persisted hand, player,
street, action number and street action number. A temporary table checks
nullable booleans and fixed-point values. The comparison explicitly forces
`BatchHandLoader`, so the small-population optimization cannot bypass it.

PostgreSQL additionally receives a real invalid batched query and real invalid
individual queries for the three optional legacy reads. Each high-level reader handles a missing column. A query after each
failure verifies that a pending change made before the reads survives,
including when the optional splash reader invokes its rollback hook.

The run covers repository fixture hands, not a production database or every
Mixed Games variant. The synthetic profile supplied by the harness is a test
rule profile and does not establish room-specific betting rules.
