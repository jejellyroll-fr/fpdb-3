# KingsClub Stud Hi-Lo completion

Synthetic certification at `16ac1b568ec666602f8b2b9cd5eca14c695a4f6e`, Python 3.11.16, macOS ARM64.

| Backend | Version | Result |
| --- | --- | --- |
| SQLite | 3.55.0 | Passed |
| PostgreSQL | 16.16 | Passed |
| MariaDB | 13.1.2 | Passed |
| MySQL | 8.4.13 | Passed |

All 16 tests passed with the three disposable server databases enabled.
The tests cover direct completion, normal bring-in, all folds on third,
all-in runouts, shifted and absent markers, contradictory cards and a separate
2-7 Razz control. Mutations check a street offset and a fabricated bring-in.
The importer test checks seat awards and profit, action order, reconstructed
cards, fresh connections, duplicate retries and conflicting retries.
The wider KingsClub and Stud regression run passed 129 tests with three
optional server tests skipped.

Run `python -m pytest -o addopts= -q tests/test_kingsclub_stud_completion_2214.py`.
For servers, set `FPDB_W2_SQL_CONFIG` to a JSON file containing separate empty
loopback databases for `postgresql`, `mariadb` and `mysql84`. Each entry needs
`host`, `port`, `user`, `password` and `database`, with database names starting
with `fpdb_w2_repair_`. Set `FPDB_REQUIRE_REPAIR_SQL=1` to require all servers.
Keep credentials outside the repository. The tests verify engine identity and
empty catalogs before creating tables and remove their tables afterward.
