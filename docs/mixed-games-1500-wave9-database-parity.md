# Wave 9 database parity

## Scope and reproduction

`tools/wave9_database_parity.py` runs repository PokerStars five-card draw and
2-7 triple-draw fixtures with synthetic hand numbers in disposable databases.
It copies the example configuration into the temporary directory and overrides
all database parameters. No existing database service or user configuration is
used. Each server is a child process with its own data directory and random
port. PostgreSQL uses a private Unix socket with TCP disabled. MariaDB binds
only to loopback. Child servers receive a restricted environment and private home. The script stops only the processes it started.

```sh
python tools/wave9_database_parity.py --engines sqlite postgresql mariadb
python tools/wave9_database_parity.py --engines mysql --mysql-binary /path/to/mysql-8.4/bin/mysqld
```

PostgreSQL requires `initdb` and `postgres` on `PATH`, plus `psycopg`.
MariaDB requires `mariadbd`, `mariadb-install-db` and `pymysql`.
MySQL requires a genuine 8.4 `mysqld` and `pymysql`. The version check rejects
MariaDB for the MySQL run. Run each server with a non-root local account.

## Results

| Engine | Version | Result | Batched / individual SELECTs |
| --- | --- | --- | --- |
| SQLite | Python runtime | PASS | 10 / 15 |
| PostgreSQL | 16.16 | PASS | 10 / 15 |
| MariaDB | 13.1.2 | PASS | 10 / 15 |
| MySQL | 8.4.13 | PASS | 10 / 15 |

The host's default `mysqld` was MariaDB. The MySQL run used a separate
Homebrew MySQL 8.4 bottle extracted under the campaign's temporary directory.
The bottle SHA-256 was
`f2717a65b9ac864d4109f3183dfde3e29473ca30912d189f54200ae5b8fa989d`.
The private executable was relocated to the existing libraries and a private
zlib dependency. No global installation or shared server was used. MySQL X
was disabled for the isolated process.

The cumulative validation SHA `08327700c85b82eca17a6b7a1bac20826eb69413`
was exercised again with the isolated server harness. The run produced the
same SHA-256 on all four engines:
`819abd484265567596d528e75c9f5bf10358af3288c5887a35d81b4cfb761b45`.
There were 70 ledger rows and eight successful batch reads with zero batch
failures in the SELECT comparison. The count includes the explicit hand-ID
query used to force the batched path for the small fixture.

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
individual queries for the three optional legacy reads. The expected error is
raised and a subsequent `SELECT 1` succeeds after each failure. This verifies
transaction recovery on the actual driver.

The run covers repository fixture hands, not a production database or every
Mixed Games variant. The synthetic profile supplied by the harness is a test
rule profile and does not establish room-specific betting rules.
