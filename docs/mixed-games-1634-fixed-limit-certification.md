# Fixed Limit certification for #1634

## Scope and reproduction

This report covers synthetic policy behavior and reconstruction using the
repository's authorized draw fixtures. It does not establish room rules.
The comparison uses the pre-#1570 revision
`8fa247f5ae083d26b6872579bd1f693fa5c450ef` and the current checkout.
The explicit test policy is `1634-explicit-v1`; SQL evidence uses
`1634-sql-v1`. Both are synthetic. The production resolver is checked separately.

Run the following from a checkout with the baseline revision available.

```sh
python -m tools.certify_fixed_limit_1634
python -m pytest -q tests/test_fixed_limit_certification_1634.py tests/test_wave10_backend_parity.py
```

The comparison emits one row per decision and policy. Five decisions across
four policies produce 20 rows. Twelve are unchanged. The eight changed rows
are explained below. The default comparison uses a one-unit bet, four-unit cap
and no reopening threshold. The other comparisons use a 0.75 threshold.

| Decision | Policy | Raise before → after | Cap units before → after |
| --- | --- | --- | --- |
| short-cumulative:A | default | unknown → unknown | 2 → 1 |
| short-cumulative:A | legacy | yes → unknown | 2 → 1 |
| short-cumulative:A | on | yes → yes | 2 → 1 |
| short-cumulative:A | off | yes → no | 2 → 1 |
| intermediate-caller:D | default | unknown → unknown | 2 → 1 |
| intermediate-caller:D | legacy | no → no | 2 → 1 |
| intermediate-caller:D | on | no → no | 2 → 1 |
| intermediate-caller:D | off | no → no | 2 → 1 |

The old implementation counted the combined 0.40 and 0.60 increases as a
second full bet. The current policies keep cap charging separate from
individual reopening. The original bettor faces 1.00, while the intermediate
caller faces 0.60. Accumulation is explicit for reopening. The unacted player
retains a raise right. Opening, full-bet and single-short-bet rows are unchanged,
as are call and bet rights in all comparison rows.

## Evidence and exclusions

Tests cover bounded cap uncertainty, invalid unbounded sequences, missing and
short big blinds, dead posts, final-draw thresholds and response independence.
The existing D02, D04, D07–D09 and D13 controls cover stack, population,
responsive opponents and all-in draw participation. A heads-up pot alone
cannot establish the tournament field size. The 40/100 Fold vs Pat and 1/3
legal check-raise controls remain in the existing oracle suites.

The ledger is compared by decision identity and metric after import,
reimport and cache reconstruction. The SQL parity test also compares policy
facts across SQLite, PostgreSQL and MySQL when disposable databases are
provided. The local certification ran all three engines. No room activation,
default layouts, legacy data or PT4 jobs, files and expectations are changed.
NLHE and PLO are excluded from the Fixed Limit resolver. The synthetic
explicit policy provides a negative control against missing policy evidence.

An additional run at `8542ee91eccdd3c65f5dda7b5f9a21148aceed2e`
used MySQL 8.4.13 on macOS ARM64. The fixed-limit and backend parity suites
returned 45 passed and 2 skipped. The PostgreSQL cases were skipped in this
MySQL-only run. The server and both empty scratch databases were temporary,
with a restricted account on loopback.

```sh
FPDB_TEST_DATABASES=mysql python -m pytest -q -o addopts= --disable-warnings \
  tests/test_fixed_limit_certification_1634.py tests/test_wave10_backend_parity.py
```

Set `FPDB_MYSQL_HOST`, `FPDB_MYSQL_PORT`, `FPDB_MYSQL_USER`,
`FPDB_MYSQL_PASSWORD`, `FPDB_MYSQL_DB` and `FPDB_MYSQL_REVERSED_DB`
to the dedicated server and separate `fpdb_wave10_` databases.

Unknown means the available evidence cannot establish the applicable right.
Unknown decisions do not enter a known-eligible denominator.

## Verification on development ce9dd09f

On macOS ARM64, Python 3.12.14, SQLite 3.53.1, PostgreSQL 16.16 and
MariaDB 13.1.2, the following run passed 47 tests. PostgreSQL and MariaDB
used separate temporary server directories and fresh databases for each import
order. The servers were stopped and their directories removed after the run.
MariaDB was exercised through the MySQL driver. A MySQL server build remains
unverified by this run.

~~~sh
FPDB_TEST_DATABASES=postgresql,mysql python -m pytest -q \
  tests/test_fixed_limit_certification_1634.py tests/test_wave10_backend_parity.py
~~~

Configure the disposable database connections with the `FPDB_POSTGRES_*` and
`FPDB_MYSQL_*` variables described in `wave10-database-parity.md`. Both
`*_REVERSED_DB` databases were provided for the reverse import order. The
parity test compares policy facts and decision IDs before and after cache
rebuild across all three engines. The run reported 505 warnings.

## Français

La valeur « inconnue » indique que les éléments disponibles ne permettent pas
de déterminer le droit concerné. Ces décisions sont exclues du dénominateur
des décisions éligibles connues. Une relance cumulée exige une politique
explicite. Un pot à deux joueurs ne permet pas de déduire la population du
tournoi. Les profils synthétiques ne constituent aucune preuve de règle de salle.
