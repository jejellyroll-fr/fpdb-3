# Draw Research benchmark

The benchmark imports synthetic histories into a disposable SQLite database. It
extends the Wave 9 methodology with three repository fixtures, seeded player
rotations and a labelled variation of a Triple Draw declaration. The manifest
records fixture hashes, history hash, distribution and seed. These histories
provide limited synthetic coverage of real play. The optional missing-evidence
mode clears discard evidence on a deterministic subset of imported hands.

Before measuring, the runner independently hashes the ordered persisted site
hand IDs and compares them with the requested ID range. The result appears in
`persisted_identity`. This detects missing or substituted hands even when all
report modes agree. The check is included in setup time and does not validate
settlement amounts or the correctness of individual decision rows.
The server runner performs the same check before measuring and verifies the
SQLite reference population independently. IDs are compared as stored in the
integer column.

Run from the repository root with the application dependencies installed.

```sh
python tools/benchmark_draw_stream.py --hands 0 1 39 40 127 128 129 1000 --runs 3 --warmups 1
python tools/benchmark_draw_stream.py --hands 40 --runs 1 --warmups 0 --memory --stages --missing-evidence --player Draw0 --draw-number 1
python tools/benchmark_draw_stream.py --hands 10000 --max-hands 10000 --runs 1 --warmups 0 --bounded-only --stages
python tools/benchmark_draw_stream.py --hands 100000 --max-hands 100000 --check-capacity --estimated-disk-budget-mib 30000
```

The default ceiling is 1,000 hands. Before raising it, check free disk space
and memory. The bounded detail spool is temporary and measured separately from
the imported database. At 10k it occupied approximately 1.19 GB. A 100k run
requires substantially more space. The extrapolation is for capacity planning
only. `--check-capacity` prints a JSON estimate and exits without importing.
With `--estimated-disk-budget-mib`, a run is rejected before import if the
estimate exceeds the budget or available temporary space. The estimate uses
256 KiB per requested hand plus a 64 MiB reserve, based on the observed 10k
spool and additional headroom for the database and input. This is a planning
estimate, with no runtime disk quota or guarantee against concurrent disk use.
The temporary directory follows Python's normal `TMPDIR`/`TEMP` selection.
If SQLite reports a full disk during measurement, the command exits with
status 2 and writes an `aborted` JSON record to stderr. Earlier completed
sizes may already be present on stdout. An aborted size has no sample.
The estimate cannot reserve space against other processes.

An attempted paired 1,000-hand run on revision
`bcc857812` passed preflight but encountered `SQLITE_FULL` before producing
a sample. No 1,000-hand p95 is claimed from that attempt. Retry with more
available temporary space and the same seed and cache settings.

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
peak. `--stages` runs a separate bounded pass. Selection, SQL execution and
row transfer, hand construction and decision context are timed exclusively
when nested. Aggregation and spooling include the remaining unattributed
summary work. Enumeration and serialization are timed separately.
Instrumentation adds overhead, so use paired samples for latency budgets.
SQL timing covers source cursor operations and excludes the private spool.

### Exclusive stage profile at the 129-hand boundary

The [raw 20-sample run](benchmarks/draw-1608/sqlite-129-cold-20-exclusive.json)
used clean revision `7fe8956ccc573457746d69203c214e92c8af8800`, seed 920,
Apple M5 arm64, 16 GiB RAM, Python 3.11.15 and SQLite 3.50.4.
The SHA-256 of the raw file is
`6b1e615850055552badfa75b496e5ae75d7630faf234df958abe619f60d89603`.

```sh
python tools/benchmark_draw_stream.py --hands 129 --runs 20 --warmups 1 --bounded-only --stages --memory --isolated-rss --cache cold
```

The bounded automatic summary median was 744.116 ms and nearest-rank p95
861.748 ms. The full enumeration median was 890.8405 ms and p95
1,099.957 ms. The separate stage pass measured 566.208 ms for aggregation
and spooling, 237.892 ms for decision context, 33.719 ms for hand
construction, 8.744 ms for SQL and transfer, 0.496 ms for selection and
170.527 ms for enumeration and serialization. Peak traced allocations were
6,226,903 bytes and isolated peak RSS was 120,799,232 bytes.

Cold refers to the application cache. These measurements cover a synthetic
129-hand population and one loader and report mode. The p95 is based on 20
samples and should not be extrapolated to 10k or 100k hands.

## Isolated RSS measurements

Use `--isolated-rss` to measure each loader and report mode in a fresh
process against the same imported database. The reported process high-water
mark includes interpreter startup, opening the database, report construction
and full digest enumeration. It excludes population generation and import.
It is a separate sample and does not change the paired timing measurements.
Platforms without `resource.getrusage` report `null`. Use `--memory` as well
to collect separate Python allocation peaks. Neither measurement is a memory
limit.

```sh
python tools/benchmark_draw_stream.py --hands 40 --runs 1 --warmups 0 --isolated-rss
```

The worker verifies its evidence digest against the paired runs. The
`isolated_peak_rss_bytes` field contains the per-mode measurements.

### 10,000-hand isolated sample

The [raw sample](benchmarks/draw-1608/sqlite-10000-isolated-rss.json) was run
on clean revision `913916ab60f93342e7c31794d1086a145a2ea9f2` on macOS arm64,
Python 3.13.13 and SQLite 3.55.0, using

```sh
python tools/benchmark_draw_stream.py --hands 10000 --max-hands 10000 --runs 1 --warmups 0 --bounded-only --isolated-rss --estimated-disk-budget-mib 4096
```

Bounded automatic loading took 92.8 s to summary and 105.4 s through full
enumeration. The isolated process peaked at 210,190,336 bytes RSS. The parent
process peaked at 1,134,198,784 bytes including import and earlier work.
The temporary spool occupied 1,207,431,168 bytes. The isolated worker's
digest matched the timed sample. This single sample does not establish p95 or
compare individual loading with materialized reporting at 10,000 hands.

### Large imports

Use `--import-batch-size 1000` to import the generated history in consecutive
files into the same SQLite database. The report still reads one database
containing the full population. The batch size affects setup time and importer
memory, and is recorded in the result. The default of zero imports one file.

An initial 100,000-hand single-file attempt on revision
`8547fb881f340360f0587608fdc6f4cf58cd27f7` was stopped during import after
macOS reported a 15.3 GiB physical footprint on a 16 GiB host. No report timing
or digest was produced. The partitioned results below describe a different
measurement and cannot substitute for a full-database result.

### 100,000-hand single-database sample

The [raw sample](benchmarks/draw-1608/sqlite-100000-batched-isolated-rss.json)
was collected on clean revision `f14c5f3a154acee4bad1cfac06bb4cc50bd315ee`
on the same Apple M5, 16 GiB host, Python 3.13.13 and SQLite 3.55.0.

```sh
python tools/benchmark_draw_stream.py --hands 100000 --max-hands 100000 --runs 1 --warmups 0 --bounded-only --import-batch-size 1000 --isolated-rss --estimated-disk-budget-mib 30000
```

Setup took 693.2 s. The bounded report took 888.4 s to summary, 888.4 s to
the first page and 1,089.7 s through enumeration and hashing. Its isolated
process peaked at 293,552,128 bytes RSS. The parent high-water RSS including
setup was 514,310,144 bytes. The spool occupied 12,060,405,760 bytes and the
source issued 8,069 SELECTs. The isolated worker matched the timed digest
`318563d9dd3f76a67af4eaf8604e87c266465aed03adfb75af2bac4801592017`.

This is one bounded-only sample. It does not establish a p95, a 100k
materialized comparison or server performance. The run logged 33,565
auto-balancing warnings for the synthetic Badugi population. Its digest
checks reproducibility of the report, not monetary correctness of those
hands. The fixture and parser need separate financial reconciliation before
these results can certify settlement data.

The current population generator uses policy v2. It corrects the synthetic
Badugi copy to a 4,500-chip pot and 5,000-chip starting stacks. The original
fixture remains unchanged. The sample above used the earlier policy and its
manifest digest therefore differs from v2.

### Corrected 100,000-hand sample

The [v2 raw sample](benchmarks/draw-1608/sqlite-100000-v2-batched-isolated-rss.json)
uses the command above on clean revision
`631782a990c1b5bfedf3cc146a2cfade07f4d321`, on the same host and runtime.
Setup took 822.0 s. The summary took 871.0 s, the first page 871.0 s and
enumeration with hashing 1,030.4 s. The isolated worker peaked at 320,274,432
bytes RSS. The parent high-water RSS including setup was 666,959,872 bytes.
The spool occupied 12,060,405,760 bytes and the source issued 8,069 SELECTs.
The isolated worker matched the timed digest
`f46c8cdbe21fbd84aecfccfc7ab7d174b1a2623e50b1673468df2f6069617997`.
The run log contained no auto-balancing warnings or tracebacks.

This remains one bounded-only sample with a synthetic population. It does
not establish p95, materialized parity at 100k or native settlement correctness.
The v1 and v2 populations differ, so their timings are not a controlled
performance comparison.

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

Partitioned SQLite and local server results are described below. Remote
network performance, MySQL and full-scale traced allocations remain
unmeasured. No required CI or PT4 configuration is changed.

## Controlled SELECT delay

`--select-latency-ms` sleeps once per source SELECT in SQLite. This models a
fixed round trip and leaves the private spool unchanged. It does not measure
network transport, server execution, transaction latency or result transfer.
The accepted range is 0–100 ms per SELECT. Large populations can still take
substantial time with delay enabled.
The recorded injected delay is the requested sleep total, excluding scheduler
overhead. Separate stage profiling does not include the injected delay.

```sh
python tools/benchmark_draw_stream.py --hands 40 --runs 3 --warmups 1
python tools/benchmark_draw_stream.py --hands 40 --runs 3 --warmups 1 --select-latency-ms 1
```

The [baseline](benchmarks/draw-1608/sqlite-40-latency-baseline.json) and
[1 ms run](benchmarks/draw-1608/sqlite-40-latency-1ms.json) used clean revision
`97b5b89b661ce9a46900269578fb741a21deae17`, seed 920 and identical manifests.
The four modes produced the same evidence digest in both runs. These are
exploratory medians from three samples on the recorded host.

| Mode | SELECTs | Baseline summary ms | 1 ms delay summary ms |
| --- | ---: | ---: | ---: |
| Materialized, individual | 281 | 165.598 | 546.204 |
| Materialized, automatic | 9 | 163.754 | 188.267 |
| Bounded, individual | 283 | 202.160 | 596.240 |
| Bounded, automatic | 11 | 193.840 | 257.299 |

The runs were collected separately, so differences also include host noise.
They cannot be attributed solely to the injected delay. The expected injected
total is the SELECT count multiplied by 1 ms.
Real client/server measurements and full-scale profiling remain outstanding.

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

### 100k partitioned result · 2026-12-29

The [raw 100k samples](benchmarks/draw-1608/sqlite-100k-partitions.jsonl) and
[summary](benchmarks/draw-1608/sqlite-100k-partitions-summary.json) were collected
on clean revision `ee1710238288de7b2aa6c0a921862b01c8da7ac9`, Apple M5,
16 GiB RAM, macOS arm64, Python 3.13.13 and SQLite 3.55.0. Temporary databases
and spools used a dedicated RAM volume. The 782 partitions contain 100,000
distinct persisted hand IDs. Every bounded report digest matched its
materialized reference. The coordinator verified contiguous identity ranges.
The raw file SHA-256 is
`748a71df441c03bcb90413585ac96910721d03da28e3554e14d0cef4794603f2`.

| 128-hand partition metric | Median ms | Exploratory p95 ms |
| --- | ---: | ---: |
| Setup and import | 1,179.314 | 1,397.733 |
| Summary | 543.355 | 658.613 |
| First page | 544.563 | 662.611 |
| Enumeration and digest | 679.128 | 821.348 |
| CPU | 675.057 | 796.902 |

These are 781 different 128-hand partitions. The final 32-hand partition is
excluded from this table. The p95 describes variation across different
populations and is exploratory. Maximum observed spool size was 18,382,848
bytes. Maximum process high-water RSS before the reference pass was
198,541,312 bytes, including setup and earlier work in each worker.

The separate [stage samples](benchmarks/draw-1608/sqlite-partition-stages.jsonl)
cover ten 128-hand partitions. Median stage times in ms were 350.602 for
aggregation and spooling, 184.942 for decision context, 26.753 for hand
loading including SQL, 2.782 for selection, and 116.095 for enumeration and
serialization. Aggregation and spooling dominated the measured summary stage.
These stages were collected after the normal report and reference passes.

The run used the following command with `TMPDIR` set to the dedicated volume.
The stage run used `--hands 1280 --max-hands 1280 --stages` with the same
partition size and reserve. The first attempt on the system volume stopped
with a SQLite disk-full error after 19,072 hands. Only the completed RAM-volume
run is included in the 100k result.

```sh
python tools/benchmark_draw_partitions.py --hands 100000 --partition-size 128 --max-hands 100000 --require-clean --reserve-mib 32 > draw-100k-partitions.jsonl
```

The 100k monolithic run, controlled network latency, PostgreSQL, MySQL and
MariaDB remain unmeasured. These results do not establish production budgets
or full-population latency.

### Paired SQLite measurements · 128 hands · 2026-12-29

On the same Apple M5 host, clean revision
`46e13fd02f7f548c5a786aad84fd9038415dd8b6` produced 20 measured samples per
combination after one warm-up. The seeded order was shuffled within each
iteration. All four combinations and both cache runs had the same evidence
digest. Cold clears the application game-info cache before each measurement.
Warm retains it. Neither mode flushes the operating system cache.

| Cache | Report / loader | Median summary ms | Median first page ms | Median enumeration ms | Median CPU ms | p95 summary ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Cold | Bounded / automatic | 526.2 | 527.3 | 641.1 | 637.3 | 571.6 |
| Cold | Bounded / individual | 544.4 | 545.4 | 660.8 | 654.9 | 611.6 |
| Cold | Materialized / automatic | 452.5 | 452.5 | 525.9 | 522.6 | 524.9 |
| Cold | Materialized / individual | 465.9 | 465.9 | 539.6 | 537.8 | 521.4 |
| Warm | Bounded / automatic | 530.0 | 531.1 | 648.4 | 643.9 | 580.5 |
| Warm | Bounded / individual | 559.9 | 560.9 | 679.1 | 671.0 | 652.7 |
| Warm | Materialized / automatic | 448.3 | 448.3 | 521.4 | 520.1 | 481.8 |
| Warm | Materialized / individual | 455.5 | 455.5 | 532.2 | 529.6 | 663.6 |

Raw samples are in [cold](benchmarks/draw-1608/sqlite-128-paired-cold.jsonl)
and [warm](benchmarks/draw-1608/sqlite-128-paired-warm.jsonl). Their SHA-256
values are `23de833de5e258809acdb87fe1616127e32f9ee1645ddb0e156df006d1874319`
and `082578bc515fa25d55715f0ea0f35f852c281d33118c6d9125ff7e6aacc60dd2`.
The p95 is the nearest-rank observation among 20 samples. The cold bounded
automatic and individual runs issued 11 and 1,027 SELECTs respectively.

A separate single-sample [traced allocation pass](benchmarks/draw-1608/sqlite-128-traced.jsonl)
recorded 5,380,324 bytes for bounded/automatic, 3,843,869 for
bounded/individual, 17,434,164 for materialized/automatic and 16,315,823 for
materialized/individual. These are Python traced allocation peaks, excluding
native allocations and SQLite spool size. Tracing is not included in the
paired timings.

```sh
python tools/benchmark_draw_stream.py --hands 128 --max-hands 128 --runs 20 --warmups 1 --cache cold
python tools/benchmark_draw_stream.py --hands 128 --max-hands 128 --runs 20 --warmups 1 --cache warm
python tools/benchmark_draw_stream.py --hands 128 --max-hands 128 --runs 1 --warmups 0 --cache cold --memory
```

An attempted 1,000-hand, 20-sample cold run stopped with SQLite's
`database or disk is full` during spooling. It produced no complete sample
set and is excluded from the table. The successful 128-hand measurements
cannot establish 1,000-hand or larger p95 values.

### Local server measurements · 128 hands

PostgreSQL 16.16 used a local Unix socket. MariaDB 13.1.2 used loopback TCP. Each run used a fresh database and seed 920 on revision `6ad0b24244715b1f5fb6b94aa34624405a7f2f3a`. Each mode has 20 samples in shuffled order. The application cache was cleared before each sample. Server and OS caches were retained.

The 1 ms delay was injected per execute or transaction call. Driver time includes execution and fetching. The reference pass compared complete logical reports with SQLite, replacing only the database local player ID within source identities. Player names and all other source fields remain compared. All four runs matched logical digest `0f6ecefa617f56f3ab67809ced900b33be8b2ed4b33fa84671ff48c605e914f5`.

| Backend | Delay ms | Report / loader | Median summary ms | p95 summary ms |
| --- | ---: | --- | ---: | ---: |
| postgresql | 0 | bounded/automatic | 1179.5 | 1249.5 |
| postgresql | 0 | bounded/individual | 1252.3 | 1326.8 |
| postgresql | 0 | materialized/automatic | 967.2 | 1023.3 |
| postgresql | 0 | materialized/individual | 1069.6 | 1131.6 |
| postgresql | 1 | bounded/automatic | 569.9 | 1572.5 |
| postgresql | 1 | bounded/individual | 1896.0 | 1964.8 |
| postgresql | 1 | materialized/automatic | 477.6 | 1224.2 |
| postgresql | 1 | materialized/individual | 1952.6 | 2044.8 |
| mariadb | 0 | bounded/automatic | 549.7 | 631.6 |
| mariadb | 0 | bounded/individual | 687.8 | 739.2 |
| mariadb | 0 | materialized/automatic | 462.0 | 488.7 |
| mariadb | 0 | materialized/individual | 603.1 | 644.0 |
| mariadb | 1 | bounded/automatic | 627.2 | 945.3 |
| mariadb | 1 | bounded/individual | 2048.3 | 2576.7 |
| mariadb | 1 | materialized/automatic | 543.6 | 800.8 |
| mariadb | 1 | materialized/individual | 2131.5 | 2405.3 |

Raw samples and SHA-256 values

* [postgresql-128-delay-0.json](benchmarks/draw-1608/postgresql-128-delay-0.json) `bb1e308c7b03154efa50eef0e86976a543297c44ce826286681c578be9ed71c1`
* [postgresql-128-delay-1.json](benchmarks/draw-1608/postgresql-128-delay-1.json) `0039240e887ae2e5e2841bb7ad93895c6ce9d7158d74f1a9de044c76c7ac90ef`
* [mariadb-128-delay-0.json](benchmarks/draw-1608/mariadb-128-delay-0.json) `d92e988a28120114d2a493a5200ebbd54152c9525188c4b43e2ec3df8b857997`
* [mariadb-128-delay-1.json](benchmarks/draw-1608/mariadb-128-delay-1.json) `8445a2ee75cc4e80719bab90ef5310c77db16084b971ef0ad904228d8d779546`

Run `python tools/benchmark_draw_server.py --backend postgresql --host SOCKET_DIRECTORY --port PORT --user USER --hands 128 --runs 20 --latency-ms 0`. Use `--backend mariadb --host 127.0.0.1` for MariaDB. Set `FPDB_BENCH_PASSWORD` if needed. The account must create and drop databases. Repeat with `--latency-ms 1` for the injected delay.

MySQL itself and larger server populations remain unmeasured. These local timings do not establish remote network performance.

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

### PostgreSQL 10,000-hand profile on Python 3.12

The [raw profile](benchmarks/draw-1608/postgresql-10000-bounded-py312.json)
used clean revision `7032d6b3c6d5f9ad39f4aa67fe188b53b0ce4f05`, macOS arm64,
Python 3.12.14 and PostgreSQL 16.16. Its SHA-256 is
`362d16d08439f399c00e2c5d39f9ac5fb7a657764133f729926f26baffb57699`.
The run used a fresh loopback-only disposable cluster with fsync, full-page
writes and synchronous commit disabled. These settings are unsuitable for
durability measurements.

```sh
python tools/benchmark_draw_server.py --backend postgresql --host 127.0.0.1 --port PORT --user USER --hands 10000 --max-hands 10000 --runs 1 --profile-bounded --disk-budget-mib 4096
```

The persisted identity check covered 10,000 hands. The summary took
50,134 ms and enumeration took 61,441 ms, with 863 SELECTs and a
1,210,580,992-byte spool. The process peak including setup was 178,765,824
bytes RSS. The separate stage profile recorded 17,996 ms for aggregation and
spooling and 13,069 ms for decision context. The run logged schema bootstrap
warnings about missing Players and Sites tables before completing successfully.
This single sample does not establish a p95 or a 100,000-hand server result.
The 100,000-hand attempt was stopped at the free-disk threshold before a
sample was produced. Repeat on a host with sufficient temporary space.

The 100k bounded run at revision `026973e9b36081f2d2afa5cdba74ba0fa6fb4f84`
was interrupted after about 51 minutes during detail enumeration. The
supervisor sampled a peak Python RSS of 4,937,039,872 bytes, with a 6 GiB
ceiling and a 20 GiB minimum free-disk threshold. The private spool reached
about 12 GB. A process sample showed SQLite repeatedly scanning the OFFSET
query. The temporary cluster and spool were removed. No completed 100k
timing or digest is claimed. Indexed keyset pagination addresses that scan;
repeat the full-scale profile after it is integrated.

### Verify the published 100k partition evidence

The following command streams the raw samples and checks contiguous hand
identities, fixture provenance consistency, reference digests, distributions,
resource maxima, medians, nearest-rank p95 values and the raw SHA-256.

```sh
python -m tools.verify_draw_partitions docs/benchmarks/draw-1608/sqlite-100k-partitions.jsonl docs/benchmarks/draw-1608/sqlite-100k-partitions-summary.json
```

This checks the recorded evidence for internal consistency. It does not rerun
the database measurements or establish full-population latency.

## Paired SQLite boundary measurements

The [raw samples](benchmarks/draw-1608/sqlite-boundary-paired-cold-20.jsonl)
were collected on clean revision `eddcc04a9d0e55e1e2245462323e0b4dfeb6bd5b`
on macOS 27.0.1 arm64, Python 3.13.13 and SQLite 3.55.0. The file SHA-256 is
`956b1b8bea1454962afb1d6ae313f7698e9762314475065b46bd665a8a9a9ead`.
Each size has 20 measured samples per mode after one warmup, with shuffled
paired order and seed 920. The application cache was cleared for each sample.
OS caches were retained. All four modes matched the ordered evidence digest
at each size, and persisted hand IDs were checked independently.

```sh
python tools/benchmark_draw_stream.py --hands 127 128 129 --runs 20 --warmups 1 --cache cold --estimated-disk-budget-mib 256
```

| Hands | Mode | Summary median / p95 ms | Enumeration median / p95 ms |
| ---: | --- | ---: | ---: |
| 127 | materialized/individual | 488.649 / 515.268 | 562.593 / 597.003 |
| 127 | materialized/automatic | 468.131 / 491.062 | 541.759 / 567.902 |
| 127 | bounded/individual | 630.681 / 717.730 | 745.408 / 836.167 |
| 127 | bounded/automatic | 619.231 / 660.434 | 729.749 / 791.538 |
| 128 | materialized/individual | 528.332 / 561.744 | 618.135 / 646.750 |
| 128 | materialized/automatic | 507.962 / 532.806 | 589.099 / 625.246 |
| 128 | bounded/individual | 663.457 / 704.620 | 797.981 / 823.046 |
| 128 | bounded/automatic | 635.243 / 719.510 | 770.876 / 854.063 |
| 129 | materialized/individual | 499.753 / 556.808 | 574.618 / 642.472 |
| 129 | materialized/automatic | 474.726 / 543.485 | 551.889 / 625.676 |
| 129 | bounded/individual | 623.792 / 750.882 | 745.900 / 906.048 |
| 129 | bounded/automatic | 593.039 / 699.384 | 711.121 / 825.750 |

These measurements cover the buffer boundary with synthetic histories.
They do not establish p95 at 10k or 100k. RSS in these samples is the
process high-water mark, including setup and earlier modes. No isolated
RSS or traced-allocation pass was requested for this run.
