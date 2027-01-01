# GGPoker re-entry accounting

The summary's re-entry count excludes the initial entry. Each paid entry
is stored once in `TourneysPlayers`. The aggregate prize and finishing
position stay on entry one, matching older imports. Subsequent entries
carry the entry cost and no additional prize. Rebuys and add-ons remain
separate fields. Reports group entries by tournament and player before
calculating net and ROI.

For tournament 900000034 the synthetic summary specifies USD 10 + 1
and a USD 30 aggregate prize. Zero, one and two re-entries cost USD 11,
22 and 33, producing net results of USD 19, 8 and -3. ROI divides net
by the total paid cost. The tests import and reopen a disposable database,
check the detailed statistics and graph, and mutate a row or fee to verify
the independent expected values detect corruption.

Run the local checks with

```sh
python -m pytest -q -o addopts= tests/test_gg_reentries_2053.py tests/test_ggpoker_summary.py tests/test_tourney_results.py tests/test_sql_queries_tournament_graph.py
```

Server checks require explicitly configured, empty, disposable
`fpdb_cert` databases. Set `FPDB_2053_SQL_CERT=1`,
`FPDB_WAVE2_SQL_CERT=1`, `FPDB_TEST_DATABASES` and the loopback
`FPDB_POSTGRES_*` or `FPDB_MYSQL_*` connection variables described in
`tests/helpers/native_wave2_sql.py`. The test refuses nonempty databases.
Create a fresh database for each run. Historical impact is unknown without
authorized read-only copies and corresponding source summaries. No
background correction is performed.

CI creates separate empty fpdb_gg_2053 databases for PostgreSQL and MySQL. The MySQL test verifies version 8.4. Both backends exercise zero, one and two re-entries and repeated imports.

## Additional local SQL evidence

At revision `5193e589f`, on macOS with Python 3.13.13, the server test
passed against MariaDB 13.1.2 using a freshly
created, empty `fpdb_cert` database and a temporary account restricted to
that database. Both were removed after the run. The test exercised the
three re-entry counts, repeated imports, graph and detailed ROI.

```sh
FPDB_2053_SQL_CERT=1 FPDB_WAVE2_SQL_CERT=1 FPDB_TEST_DATABASES=mysql \
  python -m pytest -q tests/test_gg_reentries_2053.py -k 'disposable_server and mysql'
```

Set the loopback `FPDB_MYSQL_*` connection variables as described above.
This additional run does not establish MySQL 8.4 or PostgreSQL parity.

## MySQL 8.4 verification

Revision `30dc9bf93069167083772c2c571b6075df9b2247` passed the
MySQL server test on macOS ARM64 with MySQL 8.4.13. The server was initialized
in a temporary directory, bound to loopback, and stopped after the test. The
test used a new empty `fpdb_cert` database and an account restricted to it.
The result was 1 passed with 149 warnings.

```sh
FPDB_2053_SQL_CERT=1 FPDB_WAVE2_SQL_CERT=1 FPDB_TEST_DATABASES=mysql \
  python -m pytest -q -o addopts= --disable-warnings \
  'tests/test_gg_reentries_2053.py::test_paid_reentries_on_disposable_server[mysql]'
```

Set the loopback `FPDB_MYSQL_*` connection variables as described above.
Historical impact remains unknown without authorized copies and reviewed
source summaries.
