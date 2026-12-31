# Hand Review bookmark population

The viewer now selects live bookmark IDs once for the review filter. Room and
external hand identity are checked against the stored hand before membership
is used. Status and tag values remain bound parameters.

## Local evidence

The baseline is `2b2201536e77e44c90ddb58179a9dd3cd47bd4af` and the
application change is `65ef76e79`. A synthetic SQLite fixture contained
90,000 cash and 10,000 tournament hands. Its SHA-256 was
`b6f38c40e380e0f29539c8c1c01b75e05157b6c62c716906ee7b555b328fbdfd`.
The fixture used the synthetic cash and tournament histories in
`tests/fixtures/hands/pokerstars/holdem/` as templates.

On macOS arm64, Python 3.11.16 and Qt 6.12.1, the real cash viewer ran
20 warm full loads per variant and filter. Order alternated on each repeat.
Every population digest matched and every rendered page passed its ID check.
The [raw samples](hand-review-1341-samples.json) retain all 160 measurements.
The nearest-rank p95 and median in milliseconds were

| Filter | Old median | New median | Old p95 | New p95 |
| --- | ---: | ---: | ---: | ---: |
| All | 1206.0 | 1330.0 | 2042.4 | 1633.6 |
| Favorites | 1500.8 | 1440.5 | 2679.0 | 3159.3 |
| To review | 1271.6 | 1385.4 | 2308.6 | 1884.8 |
| Reviewed | 1500.7 | 1499.0 | 2691.6 | 1946.2 |

A separate alternating population-query probe gave old/new medians of
45.7/31.8 ms for favorites, 42.0/21.8 ms for to review, and 48.3/25.6 ms
for reviewed. All 96 query results matched. Full-load timings were noisy on
the shared machine. These measurements do not certify the approved baseline
budget or replace the quiet dedicated runner requested by #1341.

Run the alternating viewer benchmark from the checkout with a disposable
fixture using

```bash
QT_QPA_PLATFORM=offscreen python -m tools.hand_review_certification.benchmark_bookmark_population \
  --repo . --fixture /path/to/fixture.sqlite3 --out /tmp/bookmark-benchmark/samples.json --repeats 20
```

The fixture can be built with the existing `build_fixture` helper, overriding
its two seed paths with the synthetic histories named above. Membership tests
cover stale room and hand identities, status, any/all tags, and missing hands.
Server tests require the explicitly disposable SQL configuration used by
`tests.helpers.disposable_repair_sql`.
