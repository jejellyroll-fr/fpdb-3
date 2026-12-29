# Draw Research SQL parity

Use the isolated Wave 9 harness with the stream checks enabled.

```sh
python tools/wave9_database_parity.py --engines sqlite postgresql mariadb mysql \
  --mysql-binary /path/to/mysql-8.4/bin/mysqld --stream-parity
```

The harness starts private local servers and rejects an incorrect MySQL
version. See [the harness setup](mixed-games-1500-wave9-database-parity.md)
for dependencies and isolation details. Each engine prints its version and
driver, and the complete reference digest must agree across engines.

The stream checks compare complete reports and paged decision, transition and
detail rows after initial import, incremental import, duplicate import, cache
and situations rebuild, and reconnect. They cover player and game filters,
empty results, unknown rules, and different page sizes. A deliberately broken
batch query must fall back to individual reads. A committed action identity
edit must change the ledger, and restoring it must recover the original report.
The synthetic rule profile is a test control, not a room certification.

## Local results

Tested revision `9a86abe13` with `--stream-parity`.

| Engine | Version | Driver |
| --- | --- | --- |
| SQLite | 3.55.0 | Python 3.13.13 sqlite3 |
| PostgreSQL | 16.16 | psycopg 3.3.11 |
| MariaDB | 13.1.2 | PyMySQL 1.2.4 |
| MySQL | 8.4.13 | PyMySQL 1.2.4 |

All four engines passed with 70 reference ledger rows and the same complete
workload digest `c0c29191113bbd263845548856f512062fe2a7c2a3332417262dee27314df731`.
The forced invalid batch query produced the expected fallback warning.
Fresh database initialization also logged missing-table warnings before
schema creation on this host. The subsequent import and comparisons passed.
