# Draw Research benchmark

The benchmark imports synthetic histories into a disposable SQLite database. It
extends the Wave 9 methodology with three repository fixtures, seeded player
rotations and a labelled variation of a Triple Draw declaration. The manifest
records fixture hashes, history hash, distribution and seed. These histories
provide limited synthetic coverage of real play. The optional missing-evidence
mode clears discard evidence on a deterministic subset of imported hands.

Run from the repository root with the application dependencies installed.

```sh
python tools/benchmark_draw_stream.py --hands 0 1 39 40 127 128 129 1000 --runs 3 --warmups 1
python tools/benchmark_draw_stream.py --hands 40 --runs 1 --warmups 0 --memory --stages --missing-evidence --player Draw0 --draw-number 1
python tools/benchmark_draw_stream.py --hands 10000 --max-hands 10000 --runs 1 --warmups 0 --bounded-only --stages
```

The default ceiling is 1,000 hands. Before raising it, check free disk space
and memory. The bounded detail spool is temporary and measured separately from
the imported database. At 10k it occupied approximately 1.19 GB. A 100k run
requires substantially more space. The extrapolation is for capacity planning
only. The benchmark has no hard disk quota.

By default, the four combinations pair individual or automatic loading with
materialized or bounded reporting. Their order is shuffled with the seed.
Digests compare ordered evidence and aggregates without materializing the
bounded report. Setup time includes history generation and import. The
reported enumeration time includes hashing and serialization. The SQL trace
counts source database statements and excludes the private spool.

`--cache cold` clears the application game-info cache before each paired run.
It does not flush operating-system or database caches. `--memory` runs separate
traced-allocation samples. RSS is the process lifetime high-water mark and
includes import and earlier samples. It cannot establish a per-mode memory
peak. `--stages` runs a separate bounded pass. Hand loading includes SQL and
transfer, and aggregation includes spooling and uninstrumented work. Stage
times exclude the separately timed enumeration.

## Exploratory measurements

Raw samples and manifests are in [the benchmark directory](benchmarks/draw-1608/).
The controls and 1k/10k runs used seed 920 on an Apple M5, 16 GiB RAM,
macOS arm64, Python 3.13.13 and SQLite 3.55.0. The verified 1k and 10k
samples use clean revision `ab085ba4c45366b6425d983cfbc6a30aa907da45`.
The earlier control and stage files were collected during development.

| Hands | Mode | Summary ms | Enumeration ms | Source SELECTs |
| ---: | --- | ---: | ---: | ---: |
| 1,000 | Materialized, individual | 3,745 | 4,349 | 8,001 |
| 1,000 | Materialized, automatic | 4,342 | 4,977 | 65 |
| 1,000 | Bounded, individual | 4,701 | 5,779 | 7,017 |
| 1,000 | Bounded, automatic | 4,761 | 5,831 | 81 |
| 10,000 | Bounded, automatic | 46,470 | 77,019 | 911 |

Each mode has one measured sample. The four 1k evidence digests agree. The
10k run used bounded mode only. Its peak buffered hand count was 128, with
26 selected decisions and 84 detail rows in the largest hand. Process RSS
reached 1,696,694,272 bytes in the earlier staged run, including setup and
earlier work. The separate stage pass measured approximately 41.3 s for aggregation and spooling,
19.0 s for decision context, 3.4 s for hand loading including SQL, and
3.3 s for selection. Enumeration and serialization took 42.9 s.

Aggregation and spooling were the largest measured summary stage on this
host. Budget disk space for the spool and measure representative studies before
setting a production latency budget. One sample cannot establish p95 or
general performance. The source fixtures and their rotations do not cover
every possible betting line.

## Remaining coverage

The 100k run remains unmeasured because the available disk could not hold the
estimated spool. Client/server timings, controlled latency, separate SQL
transfer timing, 20-sample p95 and full-scale traced allocations remain
unmeasured. PostgreSQL, MySQL and MariaDB performance are untested here.
The benchmark currently supports SQLite only. No required CI or PT4
configuration is changed.

## Independent partitions

When a full run exceeds the available temporary disk or memory, profile disjoint
partitions with the following command. Each partition runs in a fresh process
and disposable profile. Its database and spool are removed before the next one.

```sh
python tools/benchmark_draw_partitions.py --hands 10000 --partition-size 1000 --max-hands 10000 --stages > draw-10k-partitions.jsonl
python tools/benchmark_draw_partitions.py --hands 100000 --partition-size 1000 --max-hands 100000 --stages > draw-100k-partitions.jsonl
```

The seeded generator preserves the same hand IDs and history bytes as the
unpartitioned population. Each worker verifies the ordered persisted IDs and
compares bounded and materialized report digests. The coordinator independently
checks each expected range and emits a final summary only after all partitions
pass. `--bounded-only` skips the materialized comparison and is recorded in the
summary. `--stages` adds a separate instrumentation pass. Output contains one
JSON record per completed partition and a final summary. An interrupted run
without the summary is incomplete.

Before each partition, the coordinator checks available temporary space against
an estimated working size and a 128 MiB reserve. Change the reserve with
`--reserve-mib`. The check cannot prevent concurrent disk use. Use
`--require-clean` to reject modified checkouts when collecting evidence.

Partition timings and process high-water RSS describe individual partitions.
They cannot establish 100k monolithic latency, memory scaling, or server-engine
performance. Use a sufficiently large isolated host for those measurements.
