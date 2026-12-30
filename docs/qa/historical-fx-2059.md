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
access. Connecting it to report views and certifying the reports on all
three database engines remain separate work.
