# NLHE bounded Research reads (#1610)

The existing opener four-bet and fold-to-three-bet explanation ledgers use
bounded reads for selection pages of at least 40 hands. Each hand still goes
through the existing factory and source-bound legality checks. Smaller pages
use individual reads. The loader restricts batching to Hold'em no-limit and
records fallback reasons without source names or SQL. Set `use_batch=False`
on `ExplanationHandle` to restore individual reads.

Tests compare counts, rates and complete ledger rows apart from the generated
snapshot identifier. Controls cover the labelled no-responder and short-raise
hands, an intervening caller, failed reads, small pages and interleaved Stud,
Draw, PLO4 and NLHE across three lots. A new request observes source edits.
The disposable-server workflow compares the same consumer on PostgreSQL and
MySQL. The Draw and other family parity suites remain in the workflow.

The opt-in benchmark can be repeated with

```sh
FPDB_NLHE_BATCH_BENCHMARK=1 python -m pytest -q -s -o addopts= \
  tests/test_nlhe_bounded_research_1610.py -k benchmark
```

One SQLite run on macOS arm64 with Python 3.13.13 used 172 synthetic copies
of repository fixtures, including 129 NLHE hands. Individual loading took
0.312 s with 705,309 peak Python allocation bytes. Batching took 0.254 s
with 1,511,987 bytes. The selected NLHE page required one read per operation
and no fallbacks. Timings include `tracemalloc` overhead and do not establish
a general speedup. These peaks do not measure process RSS.
