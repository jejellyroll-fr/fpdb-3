# Wave 10 database parity

Two historical A-5 cash hands from KingsClub and Merge were imported into
fresh isolated databases. The test compares normalized rates and decision
ledgers, round and draw-evidence filters, duplicate import, HUD cache rebuild,
and idempotent feature migrations.

| Backend | Environment | Result |
| --- | --- | --- |
| SQLite | Temporary local file | Passed |
| PostgreSQL | Dedicated PostgreSQL 16.16 instance | Passed, identical normalized results |
| MariaDB | Dedicated MariaDB 13.1.2 instance via the MySQL driver | Passed, identical normalized results |
| MySQL | Dedicated MySQL 8.4.13 instance, PyMySQL 1.2.4 | Passed, identical normalized results |

The earlier PostgreSQL and MariaDB live run passed 9 tests across the configured
backends and filter cases. The MySQL run at
`56a69ae92138bed7638d2b27e53a464a3911b609` on macOS, Python 3.13.13,
passed 13 tests with 1 PostgreSQL test skipped because it was not requested.
The dedicated MySQL instance used `lower_case_table_names=2` and a temporary
data directory. The test exercised native decision evidence, duplicate import,
reconnection, cache rebuild, policy evidence and the action mutation control.
The instance was shut down after the run. This does not establish production
room rules or cover every MySQL platform. The
opt-in test initializes tables only after verifying that the live schema is empty.
Use only a newly provisioned disposable database
with the `fpdb_wave10_` prefix and the variables described in
[the non-regression report](wave10-nonregression.md).

Run the MySQL control with `FPDB_TEST_DATABASES=mysql`, the `FPDB_MYSQL_HOST`,
`FPDB_MYSQL_PORT`, `FPDB_MYSQL_USER`, `FPDB_MYSQL_PASSWORD` and
`FPDB_MYSQL_DB` variables set to the disposable instance, then run
`python -m pytest -q -rs tests/test_wave10_backend_parity.py`.
