# Native ledger SQL verification · 2205–2208

Tested development commit `2aa0c37396aa4b0a4e87ec3868b20ae62bd4deb8` on macOS with disposable databases. Each suite uses synthetic histories and independent expected amounts. No historical database was modified.

| Suite | SQLite | PostgreSQL 16.16 | MariaDB 13.1.2 | MySQL 8.4.13 |
| --- | --- | --- | --- | --- |
| GGPoker button straddles (#2205) | Pass | Pass | Pass | Pass |
| PartyPoker inferred blinds (#2206) | Pass | Pass | Pass | Pass |
| Pacific unmatched antes (#2207) | Pass | Pass | Pass | Pass |
| Cake amounts (#2208) | Pass | Pass | Pass | Pass |

Each SQL case imports, commits, opens a fresh connection, retries the same hand and checks a conflicting retry. The tests compare per-player results and business row counts. The suites also cover parser controls and targeted mutations. The Pacific and Cake suites check invalid settlements or amounts. These results cover the synthetic cases in the tests.

Run with the server binaries and database drivers available on `PATH` and in the Python environment. The server fixtures create temporary instances. Set the optional `*_MYSQL_BINARY` variables when the MySQL binary is outside `PATH`.

```sh
FPDB_GG_2205_ENGINES=postgresql,mariadb,mysql \
FPDB_PARTY_2206_ENGINES=postgresql,mariadb,mysql \
FPDB_PACIFIC_2207_ENGINES=postgresql,mariadb,mysql \
FPDB_CAKE_2208_ENGINES=postgresql,mariadb,mysql \
python -m pytest -q -o addopts= -p no:cacheprovider --disable-warnings \
  tests/test_gg_button_straddle_2205.py \
  tests/test_party_tournament_blind_2206.py \
  tests/test_pacific_allin_ante_2207.py \
  tests/test_cake_amounts_2208.py
```
