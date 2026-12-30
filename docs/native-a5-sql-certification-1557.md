# Native A-5 SQL verification

The focused run used development revision
`eddcc04a9d0e55e1e2245462323e0b4dfeb6bd5b` on macOS 27.0.1 arm64,
Python 3.13.13 and Qt 6.12.1. The test was extended in this change to compare
stored actions, seat-level money and pot rows as well as the decision oracle.

| Engine | Version | Result |
| --- | --- | --- |
| SQLite | 3.55.0 | Pass |
| PostgreSQL | 16.16 | Pass |
| MariaDB | 13.1.2 | Pass |
| MySQL | 8.4.13 | Pass |

Each server was started in a new private temporary directory with a generated
database and account. The test imports both hands, verifies their identities,
checks 140 decision/metric rows against the published oracle, checks seat net
results and pot totals against the source, then repeats the checks after
duplicate import and cache rebuild. SQL action and pot rows are compared with
the SQLite reference using player names instead of local database IDs.

```sh
FPDB_NATIVE_A5_ENGINES=postgresql,mariadb,mysql \
FPDB_NATIVE_A5_MYSQL_BINARY=/path/to/mysql-8.4/bin/mysqld \
python -m pytest -q tests/test_native_a5_sql_parity_1557.py
```

The run returned 4 passed. The native parser and replay regression command
returned 34 passed, and the offscreen Qt replay command returned 5 passed.
The Qt check covers seat positions, draw steps, hidden cards and seeking. It
does not establish native Windows rendering or packaging behavior.

```sh
python -m pytest -q tests/test_wave10_native_a5.py \
  tests/test_native_a5_sql_oracle_1557.py tests/test_wave10_replay_bounty.py
QT_QPA_PLATFORM=offscreen python -m pytest -q -m qt tests/qt/test_native_a5_replay.py
```

Source SHA-256 digests

- KingsClub `4d273633337489bb4d243793509499bbcd0ca2918fb679eb33a8bbf2967fd77d`
- Merge `fbb2d1b34c9a67d544544785d001d7fc9133dc48d79bd1b8e4adc2c02ead92be`
- Decision oracle `e1042bcdb91bd1e3092cfdff704d400cbb38840acbb6c5772d6842c46acaa116`

This verifies the two pinned cash hands. It does not certify current room
rules, additional native sessions or other A-5 rooms.
