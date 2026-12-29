# NLHE decision explanations — #1604

Tested code revision `a9422a09174e11b67ca2fe1e6ba40b4aa60b58b3`.

The two explicit Research measures cover the opener's response to the first
preflop three-bet. The four-bet denominator requires a legal raise and a
responsive opponent. The fold denominator requires a legal fold. A fold may
therefore count when a four-bet is excluded. These measures have their own
versioned definitions and do not reinterpret existing generic frequency queries.

The request records filters, including the strict `hand_before` cutoff when
provided. The local ledger is built under a consistent read and has a unique
study token. Navigation checks the database key, room, site hand, seat, action
and source prefix against the reloaded hand. The ledger contains no cards.
The study keeps one row per selected decision and separately counts hands.

## Synthetic verification

The public #1450 fixture 99000000005 yields a counted fold and a four-bet
exclusion for no responsive opponent. Tests cover a legal zero numerator,
unknown rights, missing or changed identities, cutoff, minimum sample, cancellation,
and the real Qt replay and paging flow. A separate 200-row oracle checks
30/160 = 18.75%, 35 exclusions and 5 unknowns, with four mutation controls.

[Qt explanation dialog with synthetic data](explanation-1604-synthetic.png)

## SQL and latency

The benchmark imports 20 then 200 copies of the public synthetic fixture with
unique hand numbers into disposable databases. Both measures and both runs
produce matching decision digests across engines. Times are milliseconds for
the first and second study construction, including ledger creation. No OS cache
flush is performed. SQL counts include cursor executions during construction,
and exclude server setup and import. Paging reads only the local ledger.

| Engine | Candidates | Measure | SQL per run | First ms | Second ms |
| --- | ---: | --- | ---: | ---: | ---: |
| sqlite | 20 | Fold to 3-bet | 13 | 8.44 | 6.58 |
| sqlite | 20 | 4-bet | 13 | 6.47 | 6.22 |
| sqlite | 200 | Fold to 3-bet | 23 | 55.71 | 56.12 |
| sqlite | 200 | 4-bet | 23 | 58.43 | 59.18 |
| postgresql | 20 | Fold to 3-bet | 28 | 20.25 | 10.9 |
| postgresql | 20 | 4-bet | 28 | 9.58 | 10.61 |
| postgresql | 200 | Fold to 3-bet | 54 | 72.32 | 64.95 |
| postgresql | 200 | 4-bet | 54 | 66.88 | 65.3 |
| mariadb | 20 | Fold to 3-bet | 13 | 17.84 | 10.4 |
| mariadb | 20 | 4-bet | 13 | 10.13 | 9.85 |
| mariadb | 200 | Fold to 3-bet | 23 | 83.89 | 87.05 |
| mariadb | 200 | 4-bet | 23 | 99.94 | 82.69 |
| mysql | 20 | Fold to 3-bet | 13 | 21.17 | 11.73 |
| mysql | 20 | 4-bet | 13 | 11.95 | 11.49 |
| mysql | 200 | Fold to 3-bet | 23 | 89.19 | 102.27 |
| mysql | 200 | 4-bet | 23 | 86.36 | 89.25 |


Run `python tools/research_explanations_1604.py --engines sqlite postgresql mariadb mysql`
with `--mysql-binary` pointing to a local MySQL 8.4 server when needed.
The tool compares the complete redacted decision records after removing the
per-study token. This benchmark uses synthetic hands and does not establish
performance on a large historical database.
