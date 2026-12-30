# Draw Research · paired SQLite measurements at 1,000 hands

The [raw record](../benchmarks/draw-1608/sqlite-1k-paired-cold-20.jsonl)
was collected on clean revision `bcc857812538b49b11d1bd85299237cb7cddeaa5`.
The host was an Apple M5 arm64 with 16 GiB RAM, macOS 27.0.1, Python
3.13.13 and SQLite 3.55.0. Raw SHA-256
`785fb939ba293352628159cce247610c31cae3d1a8bfd79691e0f3db1cbb5a94`.

```sh
python tools/benchmark_draw_stream.py --hands 1000 --runs 20 --warmups 1 --cache cold --import-batch-size 128 --estimated-disk-budget-mib 320
```

Seed 920, 20 measured samples per mode after one warmup, with shuffled
paired order. Application caches were cleared between samples. OS caches
were retained. Import setup was measured separately and used batches of
128 hands. All 80 samples matched the same ordered evidence digest.
The persisted hand identity was checked against the requested range.

| Mode | Summary median / p95 ms | Enumeration median / p95 ms | SELECTs |
| --- | ---: | ---: | ---: |
| materialized/individual | 3906.253 / 4210.092 | 4510.620 / 4801.770 | 8001 |
| materialized/automatic | 3734.704 / 4096.713 | 4356.305 / 4722.988 | 65 |
| bounded/individual | 4739.584 / 5054.529 | 5626.794 / 5977.802 | 8017 |
| bounded/automatic | 4643.569 / 5266.163 | 5551.331 / 6178.712 | 81 |

The p95 is nearest rank over 20 samples. The bounded spool occupied
120,819,712 bytes in this run. RSS is a process high-water mark including
setup and earlier modes. This run did not isolate memory by mode or trace
Python allocations. It does not establish 10k or 100k p95 or remote latency.
