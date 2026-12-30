# Stud and Razz bounded Research reads (#1610)

The existing Stud first-in summary can now be run from explicitly selected
internal hand IDs with `summarize_stud_first_in_from_ids`. This first slice
supports fixed-limit Stud High and Razz. The caller supplies any proven
betting rules. Missing rules retain the existing unknown-rights behavior.

The request owns its loader and at most one lot of buffered rows. Small
requests and `use_batch=False` use the individual factory. Other variants
and limits fall back individually and are excluded from the requested
variant's rates. The result includes batch query and fallback counts.
Draw keeps its existing entry point and report behavior.

## Local checks

The tests compare existing rates and hand-level public ledgers against
individual reconstruction, including interleaved Stud, Razz, Draw, PLO and
NLHE inputs across lot boundaries. Existing labelled controls cover folded
door cards, unknown doors and later private cards. A restart test checks
that a source edit is observed by a new request.
The disposable-server test also compares the two variants on PostgreSQL
16.16 and MariaDB 13.1.2. MySQL 8.4 is covered by the scoped workflow once
its run completes.

An opt-in benchmark can be repeated with

```sh
FPDB_STUD_BATCH_BENCHMARK=1 python -m pytest -q -s -o addopts= \
  tests/test_stud_bounded_research_1610.py -k benchmark
```

One local SQLite run on macOS arm64, Python 3.13.13, used 130 copies of each
repository fixture with distinct synthetic hand IDs. Times include
`tracemalloc` overhead and the individual run ran first. Peak values are
Python allocations, not process RSS.

| Variant | Individual seconds / peak bytes | Batch seconds / peak bytes |
| --- | ---: | ---: |
| Stud High | 0.481 / 510539 | 0.439 / 1879512 |
| Razz | 0.405 / 529708 | 0.403 / 983928 |

Both batch runs used two reads per operation across two lots, with zero
fallbacks. This small, local measurement does not establish a general
speedup. PLO4 High and NLHE remain separate follow-up slices. Server and
larger-population measurements remain outstanding for those slices.
