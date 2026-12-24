# Wave 1 database certification

## Scope and environment

The comparison uses development `562441914280c0db88ce4713af32ebc53e8c74b5`
and the #1578 changes `43af60d56` and `f3b9b20b2`. Tests used only
disposable databases. PostgreSQL and MySQL were separate local servers bound
to loopback, with independent data directories. Neither was an existing
application service. Both were stopped after testing.

| Backend | Version | Live identity and import tests |
| --- | --- | --- |
| SQLite | 3.53.1 | 46 targeted tests passed, including identity and schema suites |
| PostgreSQL | 16.16 | 3 passed |
| MySQL Community | 8.4.13 | 3 passed |

The six live tests are skipped unless the explicit loopback `fpdb_cert`
databases are configured. They exercise both cache modes, three distinct
buy-in states, distinct sites, late-summary rollback, independent reconnect,
and full native tournament import and duplicate reimport. The 46 local
passes include SQLite and static SQL/schema tests. The six skipped tests
are the live tests from the ordinary local run and are the same six executed
against the servers, so they must not be added twice.

## Concurrency

Two independent transactions were synchronized immediately after the type
lookup and before insertion. With a known buy-in, both the legacy equality
and the new NULL-safe lookup produced two rows on PostgreSQL and MySQL.
The new lookup also permits the same race for unknown buy-ins. The schema
does not enforce uniqueness and this change adds no uniqueness constraint.
Sequential reuse is verified. Concurrent insertion is not guaranteed to
deduplicate. Existing rows and foreign keys are never consolidated.

## Lookup performance

Machine: macOS ARM64, Mac17,2, 10 logical CPUs, 16 GiB RAM. Each measurement
uses the real TourneyTypes DDL and a target at the end of a synthetic table
with one site and otherwise equal, non-null dimensions. Each value is the
median of five groups of 20 sequential lookups, in milliseconds per query.
Legacy equality is meaningful for this known-value population only.

| Backend | Rows | Legacy median (min–max) | NULL-safe median (min–max) |
| --- | ---: | ---: | ---: |
| SQLite | 100 | 0.004 (0.004–0.006) | 0.004 (0.004–0.004) |
| SQLite | 1,000 | 0.031 (0.028–0.032) | 0.028 (0.027–0.034) |
| SQLite | 10,000 | 0.271 (0.266–0.279) | 0.272 (0.270–0.277) |
| PostgreSQL | 100 | 0.086 (0.081–0.099) | 0.061 (0.059–0.082) |
| PostgreSQL | 1,000 | 0.199 (0.189–0.252) | 0.174 (0.160–0.187) |
| PostgreSQL | 10,000 | 1.381 (1.366–1.423) | 1.319 (1.307–1.379) |
| MySQL | 100 | 0.221 (0.210–0.229) | 0.175 (0.166–0.186) |
| MySQL | 1,000 | 1.078 (1.069–1.115) | 0.634 (0.630–0.641) |
| MySQL | 10,000 | 9.820 (9.633–11.814) | 5.088 (5.034–5.255) |

SQLite reports `SCAN TourneyTypes`, PostgreSQL a sequential scan, and
MySQL access type `ALL` on this population. The lookup remains linear
in the tested table size. No new index was introduced. One SQL statement
is issued per lookup in both versions. The lookup process's cumulative
peak RSS reached 116,654,080 bytes.

## Full import performance

Each run imports 100 generated tournament hands, based on the tracked
`tournament_pko.txt` format with distinct hand and tournament numbers.
Three fresh-schema runs were measured per backend and revision, with
`FPDB_DB_PROFILE=1`. Schema creation is excluded from elapsed import time.
The data is a synthetic workload and does not certify 100 independent native
hands. One real native-format fixture was separately imported and reimported
in the live tests.

| Backend | Baseline seconds | Current seconds | Median change | SQL calls per run |
| --- | --- | --- | ---: | ---: |
| SQLite | 5.423, 5.350, 5.362 | 5.555, 5.495, 5.466 | +2.5% | 1,419 |
| PostgreSQL | 5.584, 5.549, 5.519 | 5.702, 5.707, 5.716 | +2.8% | 1,119 |
| MySQL | 5.439, 5.417, 5.685 | 5.633, 5.256, 5.222 | −3.4% | 1,417 |

Peak process RSS in bytes, baseline/current, was 211,894,272/198,557,696
for SQLite, 207,847,424/199,098,368 for PostgreSQL, and
198,606,848/199,901,184 for MySQL. At 100 hands the median throughput is
approximately 18.7/18.2, 18.0/17.5, and 18.4/19.0 hands per second.
These small local differences do not establish a general performance gain
or regression.

## Reproduction

Run `python -m pytest -q -o addopts= tests/test_tourney_type_identity.py`
for the local identity checks. Live tests require `FPDB_TEST_DATABASES`
and the `FPDB_POSTGRES_*` / `FPDB_MYSQL_*` variables described by
`tests/test_database_backend_integration.py`. They reset the schemas of
the explicitly named `fpdb_cert` databases. Use only disposable servers.

Run `PYTHONPATH=. python tests/bench_tourney_type_lookup.py` for SQLite.
Add `--live` to include the configured disposable servers. Run
`PYTHONPATH=. FPDB_DB_PROFILE=1 python tests/bench_tourney_import.py sqlite`
or substitute `postgresql` or `mysql` for the import benchmark. Compare
the same scripts against the baseline and corrected code in isolated
checkouts. The live import benchmark resets its configured certification
database on every repetition.
