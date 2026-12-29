# Draw PAT consumer checks

`tests/test_draw_pat_sql_1637.py` imports four synthetic five-card draw
hands into disposable databases. A separately supplied, in-memory evidence
overlay proves one manual PAT and one manual D2, identifies one automatic
PAT and leaves one PAT unknown. Changing only the first cause preserves
observed 3/4 and changes voluntary 1/2 to 0/1. With no proved choices the
voluntary rate is unavailable.

The test compares the grouped and scalar observed queries, exact decision
identities, the existing `pat_1` HUD binding and complete versus paged
Research reports. It repeats after incremental and duplicate import, situations
and HUD-cache rebuild, and reconnect. Missing observations and evidence from
another hand cannot contribute a voluntary choice.

The fixture also pins relative draw comparisons and the observed Fold vs Pat
rate at 0/3. Its single draw produces terminal PAT transitions with no next
round. Multi-draw break sequences are covered by the separate transition
controls. The voluntary denominator is explicitly `voluntary-pat-v1`.

The evidence overlay is synthetic and is not stored. No voluntary HUD
binding, migration or native room cause detection is enabled. Existing
comparison and betting metrics continue to use observed exchanges. Native
evidence and any future persistence integration remain separate work.

Run the SQLite case with `python -m pytest -q tests/test_draw_pat_sql_1637.py`.
To include the local disposable servers, set
`FPDB_DRAW_SQL_ENGINES=sqlite,postgresql,mariadb,mysql` and
`FPDB_DRAW_MYSQL_BINARY=/path/to/mysql-8.4/bin/mysqld`. See the
[Wave 9 setup](mixed-games-1500-wave9-database-parity.md) for dependencies.

## Local results

Revision `83844d430` passed on SQLite 3.55.0, PostgreSQL 16.16,
MariaDB 13.1.2 and MySQL 8.4.13. The server cases used psycopg 3.3.11
and PyMySQL 1.2.4.
