# Historical currency projections

The projection API accepts immutable native amounts with an aware timestamp.
It uses the UTC date of each amount. EUR, USD and BTC rates can be supplied
directly or through a same-day intermediate currency. Missing dates are never
filled from a neighboring day.

Rates are imported locally as UTF-8 CSV with the header
`date,base,quote,rate,source`. A rate means quote units per one base unit.
The cache is written atomically. Conflicting rates and inverse duplicates are
rejected. For example, a synthetic row is
`2026-01-15,EUR,USD,1.25,synthetic`.

```sh
python -m fpdb_3_legacy.historical_fx --cache rates.csv import-rates local.csv
python -m fpdb_3_legacy.historical_fx --cache rates.csv fetch-ecb --allow-network
```

The second command explicitly requests the public ECB EUR/USD reference
history from the European Central Bank. It sends no player data. BTC rates
must be supplied locally. Reference rates are for reporting.

SwC values require a separately evidenced, dated unit rule. The optional
rules CSV has the header
`site,stored_unit,first,last,currency,multiplier,source`. Dates are inclusive.
The multiplier converts one stored unit to the stated currency. A stored
label such as mBTC alone never supplies this multiplier. Overlapping rules
are rejected. Supply rules to `RateBook` using `read_rules`.

`project_totals` reports coverage, unconverted native amounts and sources by
UTC date. It sums before rounding to two fiat decimals or eight BTC decimals
using half-even rounding. No native records are rewritten.

The projection engine is tested with synthetic rates and mocked network
access. `HistoricalFxDialog(amounts, parent)` provides an offline Qt preview
for an iterable of native amounts. It displays the target, coverage, UTC dates,
sources and unconverted units. Rates and unit rules can be loaded from local
CSV files. The dialog makes no network requests.

The All rooms native totals dialog opens the preview using the same selected
players and filters. Cash values retain each hand's UTC timestamp and
tournaments use the entry group's start time. Missing timestamps and unknown
native values are counted separately from priced values. The native BB
calculation remains independent of conversion.

Integration into the other report consumers and full backend certification
remain separate work. The native SQL parity test also compares the dated
ledger with the stored values on disposable databases.

To measure the projection cost on synthetic daily amounts, run
`python -m tools.benchmark_historical_fx --rows 100000`. The benchmark excludes
database access and UI rendering. On macOS ARM64 with Python 3.12 it projected
95,000 of 100,000 rows in 0.135 seconds on the recorded run. The remaining
5,000 rows deliberately have an unverified SwC unit.

The native and dated ledger parity test runs on SQLite, PostgreSQL and
MySQL in the database-integration job. The server cases require explicitly
provisioned loopback databases named `fpdb_fx_2059_ci`, containing only the
`fx2059_disposable_guard` marker. The test refuses other database contents.
The job uses synthetic hands and tournament re-entries. It checks the
projected identity-currency totals against the stored per-hand values and
the native totals. Cross-report conversion parity remains outstanding.
