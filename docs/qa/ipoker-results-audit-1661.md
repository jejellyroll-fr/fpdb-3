# iPoker tournament result audit

The diagnostic reads a closed, explicitly selected SQLite snapshot and a
reviewed evidence file. It never opens a profile, imports into the snapshot,
repairs rows, or refreshes caches. Supply a standalone snapshot without
SQLite journal, WAL or SHM files. The tool opens it in immutable read-only
mode, enables query-only mode, and verifies its SHA-256 before and after.

```sh
python tools/audit_ipoker_results_1661.py \
  --snapshot /path/to/closed-snapshot.sqlite3 --evidence /path/to/reviewed.json
```

Evidence is a JSON array with one record per native tournament, player and
entry. Amounts are integer minor units. A minimal illustrative record is

```json
[{"site":"iPoker","tournament":"123","player":"Example","entry_id":null,
  "rank":8,"buyin":500,"fee":50,"entry_currency":"USD",
  "prize":11392,"prize_currency":"USD"}]
```

Verify each field against the native source before supplying it. Missing
values stay unknown. Repeated identical records are deduplicated and
conflicting records remain unresolved. An unnumbered record can match only
one stored candidate with a null or first entry number. This is labelled
`unique_unnumbered` and cannot establish that an absent re-entry never
occurred. Reports contain a pseudonymous player reference and native
tournament identifiers, so review them before sharing.

Profit and ROI require explicitly complete costs and awards in the same
supported currency. To compare stored totals, also supply `entry_count`,
`extra_cost` and `other_awards`, alongside `total_cost`, `total_awards`,
`roi_currency`, `costs_complete` and `awards_complete`. Extra costs
include separately verified rebuys and add-ons. Other awards include
separately verified bounties or cash-outs. Inconsistent totals, mixed units
and nonpositive costs are excluded from aggregate ROI. A shared type count
is reported for investigation and does not authorize a type change.

## Reproducible example

```sh
python tools/compare_ipoker_imports_1661.py \
  --baseline 11d61a1d343d4d67189c0e8a8e3e8be4a3e035a3 \
  --current a2ef0d1134d68c46975e95bd8d9ca7f6facd5845 > audit-1661.json
```

The command requires both commits locally. It archives the packages into
temporary directories and imports the first hand of each of two repository
sessions into separate disposable databases. Evidence is checked against
the native headers. The following results were observed on SQLite 3.55.0.
Amounts are USD cents.

The comparison now checks the player, tournament, rank, prize, buy-in and
currency together in the first session header. Fields in a later game or a
duplicate header field cannot establish the expected result. The strict
header check is covered by synthetic tests and requires well-formed XML.

| Fixture | Baseline buy-in / fee / prize | Expected and current |
| --- | --- | --- |
| NLHE-USD-MTT-5r-201112.Sample.xml | 550 / 0 / 0 | 500 / 50 / 11392 |
| 7-StudHi-USD-STT-5-201103.txt | 550 / 0 / 0 | 500 / 50 / 1640 |

Two baseline differences and two current matches were observed. These
isolated imports do not establish the prevalence of historical errors.
ROI was excluded because complete costs and awards were not established.

## Remaining coverage

The command above uses SQLite. The audit lookup can also be exercised against
disposable PostgreSQL, MariaDB and MySQL transactions with

```sh
FPDB_1661_TEST_ENGINES=postgresql,mariadb,mysql python -m pytest -q \
  tests/test_ipoker_audit_server_queries_1661.py tests/test_ipoker_results_audit_1661.py
```

The opt-in test requires local server binaries on `PATH` and their Python
drivers. It uses synthetic tables, read-only transactions and a stale cache
control. It verifies the lookup and classifications with and without a cache.
The CLI still accepts standalone SQLite snapshots only. No live server is
opened by the CLI.

Full-session restart and duplicate import, all re-entry and currency formats,
and historical prevalence remain unverified. The snapshot diagnostic requires
independently reviewed evidence and has no automatic native XML discovery or
repair mode.
