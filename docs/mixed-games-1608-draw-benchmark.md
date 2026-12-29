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
The original benchmark supports SQLite only. The PostgreSQL runner below
uses a separate disposable cluster. No required CI or PT4 configuration is changed.

## PostgreSQL

The separate PostgreSQL benchmark initializes a fresh cluster in a temporary
directory, listens on loopback with a random password, and stops the server
on exit. It requires `initdb`, `pg_ctl` and the Python `psycopg` driver.
It never uses an existing database. The default ceiling is 1,000 hands.

```sh
python tools/benchmark_draw_postgres.py --hands 40 --runs 20 --warmups 1
python tools/benchmark_draw_postgres.py --hands 40 --runs 3 --warmups 1 --select-latency-ms 1
python tools/benchmark_draw_postgres.py --hands 10000 --max-hands 10000 --runs 1 --warmups 0 --bounded-only
```

The [raw results](benchmarks/draw-1608/) include manifests, ordered evidence
digests, SQL counts and timings. PostgreSQL 16.16 ran locally on macOS arm64.
The 40-hand baseline uses 20 measured samples per mode. The controlled delay
adds one millisecond before each source SELECT, on top of real local server
execution. It does not represent a remote network. The delay run has three
samples and is exploratory. The 1k and 10k bounded runs each have one sample.

| Hands | Mode | Median summary ms | SELECTs |
| ---: | --- | ---: | ---: |
| 40 | Materialized, individual | 186.854 | 281 |
| 40 | Materialized, automatic | 165.004 | 9 |
| 40 | Bounded, individual | 226.645 | 203 |
| 40 | Bounded, automatic | 203.201 | 11 |
| 1,000 | Bounded, automatic | 4,934.510 | 81 |
| 10,000 | Bounded, automatic | 51,774.540 | 863 |

The 40-hand modes agree on the evidence digest. The 10k enumeration took
85,673 ms including hashing and serialization. RSS is a process-lifetime
high-water mark, including import and earlier samples. A separate 40-hand
traced-allocation run is recorded in `postgres-40-memory.json`.

The 100k bounded run at revision `026973e9b36081f2d2afa5cdba74ba0fa6fb4f84`
was interrupted after about 51 minutes during detail enumeration. The
supervisor sampled a peak Python RSS of 4,937,039,872 bytes, with a 6 GiB
ceiling and a 20 GiB minimum free-disk threshold. The private spool reached
about 12 GB. A process sample showed SQLite repeatedly scanning the OFFSET
query. The temporary cluster and spool were removed. No completed 100k
timing or digest is claimed. Indexed keyset pagination addresses that scan;
repeat the full-scale profile after it is integrated.
