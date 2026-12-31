# WPN legacy chop markers

Synthetic certification at `c06a47ae33dc19eaa6067e81f85630f66ca146a8`, Python 3.11.16, macOS ARM64.

| Backend | Version | Result |
| --- | --- | --- |
| SQLite | Python bundled | Passed |
| PostgreSQL | 16.16 | Passed |
| MariaDB | 13.1.2 | Passed |
| MySQL | 8.4.13 | Passed |

The test covers zero, one and two chop markers, names containing parentheses,
unknown and explicit zero stacks, seat mapping, starting and effective stacks,
fresh connections, hand reconstruction, duplicate retries and conflicting
retries without additional business rows. The extended WPN regression run
passed 177 tests with three optional server tests skipped. The dedicated
four-engine run passed all 11 tests.

Run the local checks with
`python -m pytest -o addopts= -q tests/test_wpn_chop_stacks_2210.py`.
For server checks, set `FPDB_W2_SQL_CONFIG` to a JSON file describing separate
empty loopback databases for `postgresql`, `mariadb` and `mysql84`. Each entry
requires `host`, `port`, `user`, `password` and `database`, with database names
starting with `fpdb_w2_repair_`. Set `FPDB_REQUIRE_REPAIR_SQL=1` to require all
three servers. The test verifies engine identity and empty catalogs before
creating tables and removes its tables afterward. Keep credentials outside the
repository.
