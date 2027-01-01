# Stud completion checks across SQL backends

Source base `7032d6b3c6d5f9ad39f4aa67fe188b53b0ce4f05` was tested on
macOS ARM64 with Python 3.12.14. The tests use disposable databases and
explicit test betting policies.

| Fixture | SHA-256 |
| --- | --- |
| `tests/fixtures/hands/pokerstars/stud/7stud.txt` | `6ba673c9c619da5e8b4187f31c72204b1d9e561e9ed03c5a2c132ca76f38a92d` |
| `tests/fixtures/hands/pokerstars/stud/razz.txt` | `203769ef833c30dbba0744947f5120bc3396d8083cd1243830634d6582d605bc` |
| `regression-test-files/cash/Stars/Stud/7-StudHL-USD-400-800-201701.3bet.fix.txt` | `f602038ce885a5b1c9b7a0abe9d2eb546c3791f416b222d205c9e342a67c3e06` |

The Stud8 control records a 120 bring-in, a completion to 400, then raises
to 800 and 1,200. Before those actions the completion right is true, false,
false, false. The number of prior full raises is 0, 0, 1, 2.
The tests compare parsed decisions with SQL reload, duplicate import and
replay after a HUD cache rebuild for all three fixtures.

The new server controls passed on PostgreSQL, MariaDB and MySQL 8.4.
SQLite controls and the existing synthetic bring-in tests also passed.
To repeat the server checks, install the server binaries and set
`FPDB_STUD_COMPLETION_ENGINES=postgresql,mariadb,mysql`. Set
`FPDB_STUD_MYSQL_BINARY` to the MySQL 8.4 executable if needed, then run

```sh
python -m pytest -q tests/test_stud_completion_backends_1616.py
```

The server helper requires a non-root POSIX account and the corresponding
server binaries. Native Windows and root-run containers skip these tests.
Engine names are validated and surrounding whitespace is accepted.

The server helper creates and removes isolated instances. No production
database, historical repair, HUD counter or live policy is changed.

The additional SQLite controls cover stacks below, at and above the full
completion target, ante-only all-ins, absent responders and unknown targets.
Explicit completion cap policies are checked separately from full raises.
Cache rows are compared before and after rebuilding, including a nonempty
check. These controls use synthetic policy values.
