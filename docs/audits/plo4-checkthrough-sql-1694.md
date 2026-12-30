# PLO4 check-through SQL parity

The synthetic six-hand corpus covers one fold, call and raise for each of R1
and R2. The test compares the full grouped summary and disclosure-filtered export
with SQLite after import, duplicate import, HUD cache rebuild and reconnection.
It also verifies that the small sample withholds groups and line totals.

On macOS ARM64, Python 3.13.13, the comparison passed with SQLite 3.55.0,
PostgreSQL 16.16, MariaDB 13.1.2 and MySQL 8.4.13. The targeted suite passed
35 tests, including the export and semantics controls. Database servers were
initialized in temporary directories and stopped after each test.

Run the default SQLite check with
`python -m pytest -q tests/test_plo_checkthrough_sql_parity_1694.py`.
To include locally installed disposable servers, set
`FPDB_PLO_ENGINES=postgresql,mariadb,mysql` and set `FPDB_PLO_MYSQL_BINARY`
to the absolute path of a MySQL 8.4 `mysqld` in its installation prefix.
PostgreSQL and MariaDB utilities must be on `PATH`. Unrequested engines skip.

This verifies the small synthetic corpus. Independent exports still require
disclosure review, and interactive Study Explorer navigation is outside this
SQL test. The larger weighted-rate fixtures remain in
`tests/test_wave2_checkthrough_export.py`.
