# Draw Research · bounded SQLite at 10,000 hands

The [raw record](../benchmarks/draw-1608/sqlite-10k-bounded-cold-20.jsonl)
was collected on clean revision `0f5e10351818a2dd8f092ab4fdd3535918a5a821` on an Apple M5
arm64 with 16 GiB RAM, macOS 27.0.1, Python 3.13.13 and SQLite 3.55.0.
Raw SHA-256 `6786d8fb3658f1283abccfa5dd831830afb08c0f783c697c53f56f9e9979f43b`.

```sh
python tools/benchmark_draw_stream.py --hands 10000 --max-hands 10000 --runs 20 --warmups 1 --cache cold --bounded-only --import-batch-size 128 --isolated-rss --stages --estimated-disk-budget-mib 3000
```

Seed 920. Twenty measured samples followed one warmup. The application
cache was cleared for each sample. OS caches were retained. All 20
ordered evidence digests matched, and persisted hand IDs were checked
against the requested range. Setup was measured separately.

| Metric | Median | p95 |
| --- | ---: | ---: |
| Summary | 50.106 s | 57.556 s |
| First page | 50.108 s | 57.561 s |
| Full enumeration | 60.086 s | 67.948 s |

The p95 is nearest rank over 20 samples. The separate stage pass measured
32.017 s aggregation/spooling, 16.200 s decision context,
2.732 s SQL/transfer, 1.498 s hand construction,
0.027 s selection and 11.050 s enumeration/serialization.
The isolated worker peaked at 233,160,704 bytes RSS. The spool occupied
1,210,580,992 bytes and each sample issued 911 SELECTs.

This run covers bounded automatic loading only. It does not establish a
10k paired loader comparison, traced allocation peaks, 100k p95 or remote
network performance. The process high-water mark in the timing samples
includes setup. Stage timings come from a separate instrumented pass.
