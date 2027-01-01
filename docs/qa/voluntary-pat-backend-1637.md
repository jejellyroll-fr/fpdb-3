# Voluntary PAT backend verification (#1637)

Source revision `7260909c1cf05bd6ad1fcc0b637fa08400baa7f5`, macOS arm64,
Python 3.11.16. The test creates a fresh disposable database or server for
each engine. It imports four synthetic hands, checks incremental populations,
duplicate import, reconstruction, cache rebuild and reconnect.

| Engine | Result |
| --- | --- |
| SQLite 3.55.0 | Passed |
| PostgreSQL 16.16, psycopg 3.3.11 | Passed |
| MariaDB 13.1.2, PyMySQL 1.2.4 | Passed, existing driver deprecation warnings |
| MySQL 8.4 | Not run, no local MySQL 8.4 server |

The run reported 3 passed and 1 skipped. Each engine checked the same
decision IDs, observed 3/4 PAT, voluntary 1/2, automatic and unknown coverage,
and the 0/1 result after changing only the synthetic cause. It also checked
the observed Research and HUD consumers. The optional cause evidence is
supplied by the test. No native cause adapter or voluntary HUD binding was
enabled by this run.

```bash
FPDB_DRAW_SQL_ENGINES=sqlite,postgresql,mariadb \
  python -m pytest -o addopts= -q -s tests/test_draw_pat_sql_1637.py
```

## MySQL 8.4 and repeated backend verification

At revision `e1317cc2c3b730220758098f6f6b11fd64721995` on macOS ARM64,
Python 3.12.14, all four engine cases passed with 302 warnings. The engines
were SQLite 3.53.1, PostgreSQL 16.16, MariaDB 13.1.2 and MySQL 8.4.13.
Each server was initialized in its own temporary directory and stopped after
the test. The MySQL binary was verified as MySQL 8.4 before startup.

```bash
FPDB_DRAW_SQL_ENGINES=sqlite,postgresql,mariadb,mysql \
FPDB_DRAW_MYSQL_BINARY=/path/to/mysql-8.4/bin/mysqld \
  python -m pytest -o addopts= -q tests/test_draw_pat_sql_1637.py
```

The test still supplies synthetic cause evidence. Native cause detection and
voluntary HUD bindings remain outside this verification.
