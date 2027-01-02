# Winamax blind accounting audit

This is a bounded SQLite audit for #1662. It imports the first hand of each
of the three #1591 Winamax fixtures and a separately labelled synthetic
version with out-of-position posts moved first. It never opens an existing
profile or database. Each import runs in its own process and temporary
directory, with Auto Import and the HUD disabled.

## Reproduce

From a Git checkout with the FPDB Python dependencies installed, run

```sh
python tools/audit_winamax_blinds_1662.py \
  --baseline 11d61a1d343d4d67189c0e8a8e3e8be4a3e035a3 \
  --current eb776191ad77553bac9dedb51d21850ca68041b9 > audit-1662.json
```

Both commits must be available locally. The script archives their Python
packages into a temporary directory. A third import uses the old Winamax
parser with the current package, so that the hand accounting and statistical
rules are held constant in the parser-only comparison. The report also
includes the full revision comparison, input hashes, SQLite version,
seat-level differences and replay forced-post checks against the source.
Names and raw histories are excluded from the report. An unresolved
comparison exits with status 1. Counts for full-revision and parser-only
comparisons are reported separately.

## Observed results

The run above used SQLite on Python 3.13. The three native controls were
unchanged in both comparisons and their reconstructed forced debits matched
the posts. All three synthetic reorderings differed in both comparisons.
The old parser's replay debits disagreed with the source in each synthetic
case; the current parser matched it. These are three generated cases,
with zero confirmed native failures in this selected sample. They cannot
establish historical prevalence.

A PokerStars hand is also imported with both Winamax parser versions on the
same current codebase. Its stored results and actions were unchanged. Separate
native Winamax Hold'em controls cover a heads-up Go Fast hand and a sitting-out
seat. These controls do not establish coverage of all blind configurations.

The synthetic differences include committed amounts, profit and position.
Some also change steal and blind-defence opportunities or outcomes.
The JSON retains per-seat counters and denominators, including undefined
rates, profit in cents and big blinds, and incremental HUD cache comparisons.
A difference alone does not establish which historical rows need reimporting.

## Database lifecycle checks

Run the following test with locally installed PostgreSQL, MariaDB and MySQL 8.4 binaries.
SQLite is always included. The servers and databases are disposable and use
random credentials. No live HUD notifications are sent.

```sh
FPDB_1662_TEST_ENGINES=postgresql,mariadb,mysql python -m pytest -o addopts= -q \
  tests/test_winamax_audit_lifecycle_1662.py
```

The test imports one native fixture, reconnects, imports it again, and rebuilds
the HUD cache on the disposable database. It checks the stored seat metrics,
duplicate counts and cache values before and after each step, with saved
actions both enabled and disabled. This checks the current implementation on
each backend, not the historical differential on every backend.

On macOS ARM64 with Python 3.12.14, the combined run passed all 14 tests
with PostgreSQL 16.16, MariaDB 13.1.2 and MySQL 8.4.13 alongside SQLite.
The MySQL server is selected from `PATH` and must identify itself as MySQL
8.4. Each server uses a fresh temporary data directory and a random port.

## Remaining coverage

The differential remains SQLite-only. Historical differential coverage on
servers and authorized historical short-post and missing-blind cohorts remain
to be tested. No source database was inspected or repaired.

## Synthetic short and missing blind controls

Run `python -m pytest -q tests/test_winamax_short_post_audit_1662.py`.
The two hand-written examples cover a 15-cent all-in small blind and a
missing small blind. The worker explicitly declares the synthetic source
for this test so the statistical cache is populated. The default audit
worker continues to run without that declaration.

The checks compare source posts with replay debits, verify net commitments
and profits after returns, and compare the stored metrics with the HUD cache
before and after reconnect, duplicate import and cache rebuild. These examples
exercise the current SQLite importer only. They do not measure historical
prevalence or establish a native-room failure.
