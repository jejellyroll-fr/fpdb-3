# PLO4 bounded Research reads (#1610)

The existing preflop opportunity selection and export use bounded reads for
the default PLO4 High cash six-player scope when at least 40 hands are
selected. Other scopes retain individual loading. The reader checks the
stored variant, limit, format and number of dealt players before using a batch.
Unsupported hands and failed scope reads fall back individually.

Use `use_batch=False` on the selection or export function to restore the
individual path. Selection diagnostics report batch queries and fallback
reasons without including source names or SQL. Export contents remain
unchanged.

Tests compare full selections and exports against individual reconstruction
using multiway, incomplete-card, double-board and unsupported-family
fixtures. The disposable-server workflow also exercises this consumer.

An opt-in benchmark can be repeated with

```sh
FPDB_PLO_BATCH_BENCHMARK=1 python -m pytest -q -s -o addopts= \
  tests/test_plo4_bounded_research_1610.py -k benchmark
```

One SQLite run on macOS arm64 with Python 3.13.13 used 130 copies of
repository PLO4 fixtures with distinct synthetic IDs. The individual run
measured 0.280 s and 1,356,182 peak Python allocation bytes. The batch run
measured 0.240 s and 2,594,793 bytes, with two reads per operation across
two lots and no fallbacks. Timings include `tracemalloc` overhead and do not
establish a general speedup. Peak values are not process RSS.

NLHE remains a separate slice.
