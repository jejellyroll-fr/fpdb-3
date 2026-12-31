# PartyPoker cash blind certification

Synthetic certification at `36f63fdbe2bb10d898ea06bc4de544f3694b5047`, Python 3.11.16, macOS ARM64.

| Backend | Version | Result |
| --- | --- | --- |
| SQLite | 3.55.0 | Passed |
| PostgreSQL | 16.16 | Passed |
| MariaDB | 13.1.2 | Passed |
| MySQL | 8.4.13 | Passed |

All 16 tests passed with the three disposable server databases enabled. The
suite checks 50/100 and 25/50 on the same $10,000 header, stored seat profits,
fresh connections, identical and conflicting retries, stake-filtered report
values and bb/100. It also checks incomplete posts, short stacks, dead blinds,
straddles and two inference mutations. The broader PartyPoker regression suite
passed 48 tests before the final two mutation checks were added.

Only a unique pair of live blinds from distinct seats with sufficient stacks
can override the header. Incomplete or conflicting evidence retains the
existing header inference. Fixed-limit and tournament handling remain unchanged.
The report check uses the limits grouping. MySQL with `ONLY_FULL_GROUP_BY`
rejects the existing ungrouped-by-limits summary query, which remains outside
this change.

Run `python -m pytest -o addopts= -q tests/test_party_cash_stakes_2211.py`.
To enable servers, set `FPDB_W2_SQL_CONFIG` to a JSON file with separate empty
loopback databases for `postgresql`, `mariadb` and `mysql84`. Each entry needs
`host`, `port`, `user`, `password` and `database`, with database names starting
with `fpdb_w2_repair_`. Set `FPDB_REQUIRE_REPAIR_SQL=1` to require all servers.
Keep credentials outside the repository. The tests verify engine identity and
empty catalogs before creating tables and remove their tables afterward.
