# Draw Research MySQL profile · #1608

The [server benchmark](../../tools/benchmark_draw_server.py) traces source
queries, transactions and pooled-worker rollback. The pool cleanup test
checks that the rollback is counted and delayed once. Stage profiling is a
separate run and uses exclusive wall times. The headless benchmark measures
serialization, not GUI rendering.

## Paired 128-hand measurements

The [zero-delay](../benchmarks/draw-1608/mysql-128-delay-0.json) and
[configured 1 ms](../benchmarks/draw-1608/mysql-128-delay-1.json) samples were
collected at clean revision `4ce0eb87eed449913ca711bec5ac550a662b73a1` on
Apple M5 ARM64, 16 GiB RAM, macOS 27.0.1, Python 3.11.15 and MySQL 8.4.13.
The server was disposable and local. Application caches were cleared for
each sample. OS and server caches were retained. All modes matched the
SQLite logical reference and persisted hand identity. Order was randomized
with seed 920. Each p95 is nearest rank over 20 samples.

| Configured delay ms | Mode | Median summary ms | p95 summary ms | SELECTs | Measured delay ms/call |
| ---: | --- | ---: | ---: | ---: | ---: |
| 0 | bounded/automatic | 603.6 | 630.7 | 11 | 0.000 |
| 0 | bounded/individual | 699.3 | 777.2 | 643 | 0.000 |
| 0 | materialized/automatic | 519.0 | 549.0 | 9 | 0.000 |
| 0 | materialized/individual | 657.6 | 700.9 | 1025 | 0.000 |
| 1 | bounded/automatic | 622.0 | 662.6 | 11 | 1.504 |
| 1 | bounded/individual | 1652.1 | 1704.1 | 643 | 1.501 |
| 1 | materialized/automatic | 516.5 | 540.3 | 9 | 1.465 |
| 1 | materialized/individual | 2188.5 | 2264.1 | 1025 | 1.501 |

The sleep overshot the configured 1 ms, averaging about 1.5 ms per call.
This is a local sleep simulation, with no measured remote-network latency.
The samples contain transaction counts, rows and driver time. The separate
zero-delay bounded stage run recorded 379 ms aggregation/spooling,
157 ms decision context, 34 ms SQL/transfer, 17 ms hand construction,
0.5 ms selection and 119 ms enumeration/serialization.

## Exploratory bounded 10,000-hand profile

The [raw profile](../benchmarks/draw-1608/mysql-10000-bounded.json) was
measured at clean revision `865cc02c9f0a80fc958ca88502463b002fbbc2c9` on the
same machine and engine. One sample is exploratory and has no p95. The
10,000 persisted hand IDs were reconciled against the generated range.
Summary took 58.7 s, first page 58.7 s and enumeration 68.2 s. The separate
stage run recorded 34.0 s aggregation/spooling, 16.9 s SQL/transfer,
13.5 s decision context, 1.5 s hand construction, 0.05 s selection and
9.6 s enumeration/serialization. The process peak RSS including setup was
206 MiB. The bounded spool occupied about 1.12 GiB. This single process peak
does not establish an isolated memory growth curve. Bounded buffering
reached 128 hands; the spool grows with the detail rows.

The exploratory resource ceiling was 10,000 hands and 4,096 MiB of estimated
temporary disk. The 100,000-hand run was not attempted because its
conservative estimate exceeds that budget and the available disk. PostgreSQL
and MariaDB were not profiled in this MySQL run. No remote latency was measured.
Use bounded automatic loading for larger local studies, reserve disk for the
spool and measure the actual workload before setting a production budget.
The full 100,000-hand acceptance remains open.

## PostgreSQL and MariaDB comparisons

The [PostgreSQL 0 ms](../benchmarks/draw-1608/postgresql-128-delay-0.json),
[PostgreSQL 1 ms](../benchmarks/draw-1608/postgresql-128-delay-1.json),
[MariaDB 0 ms](../benchmarks/draw-1608/mariadb-128-delay-0.json) and
[MariaDB 1 ms](../benchmarks/draw-1608/mariadb-128-delay-1.json) files
record 20 interleaved samples per mode on isolated loopback servers.
The source revision is eb30ae260ecc4d451bcfd6e963ea478cda0c7d8b.
Application caches were cold and OS and server caches were retained.
The requested delay is per execute or transaction. Actual sleep time is
recorded in server_io and can exceed the requested delay.

| Engine | Delay | Bounded automatic median ms | p95 ms | Bounded individual median ms | SELECTs automatic / individual |
| --- | ---: | ---: | ---: | ---: | ---: |
| PostgreSQL 16.16 | 0 ms | 639.9 | 724.6 | 732.4 | 11 / 643 |
| PostgreSQL 16.16 | 1 ms | 632.5 | 667.7 | 1608.3 | 11 / 643 |
| MariaDB 13.1.2 | 0 ms | 643.0 | 669.8 | 745.2 | 11 / 643 |
| MariaDB 13.1.2 | 1 ms | 665.6 | 700.4 | 1706.5 | 11 / 643 |

Separate zero-delay profiles recorded 370 ms aggregation/spooling and
199 ms context on PostgreSQL, and 390 ms aggregation/spooling and
205 ms context on MariaDB. These are local results with synthetic data.
Remote network latency remains unmeasured.

## Exploratory bounded server 10k profiles

The [PostgreSQL](../benchmarks/draw-1608/postgresql-10000-bounded.json) and
[MariaDB](../benchmarks/draw-1608/mariadb-10000-bounded.json) runs used the
same seed, 10,000-hand ceiling and 4,096 MiB estimated disk budget as the
MySQL profile. Their persisted hand identity digests match. Each has one
sample and no reliable p95. The RSS includes setup. The server profiles do not report traced Python allocations.

| Engine | Summary s | Enumeration s | Context s | SQL/transfer s | Aggregation/spooling s | Peak RSS bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PostgreSQL | 51.3 | 62.1 | 17.2 | 1.2 | 32.1 | 319586304 |
| MariaDB | 63.5 | 72.8 | 14.8 | 30.4 | 27.9 | 317210624 |

These are separate stage passes. Aggregation and spooling include work
outside the timed regions. Local report digests can differ with database
IDs. Cross-engine logical digests were verified on the 128-hand runs.
The first MariaDB attempt failed while removing a temporary table file.
The successful retry used a dedicated server temporary directory.

~~~sh
python tools/benchmark_draw_server.py --backend postgresql --host 127.0.0.1 --port PORT --user USER --hands 10000 --max-hands 10000 --profile-bounded --disk-budget-mib 4096 --seed 920
python tools/benchmark_draw_server.py --backend mariadb --host 127.0.0.1 --port PORT --user USER --hands 10000 --max-hands 10000 --profile-bounded --disk-budget-mib 4096 --seed 920
~~~

## SQLite 10k and 100k context

The [10k stage run](../benchmarks/draw-1608/sqlite-10k-stages.jsonl)
at eb30ae260ecc4d451bcfd6e963ea478cda0c7d8b used a 3,000 MiB
estimated disk budget and 128-hand import batches. Summary took 49,155 ms
and full enumeration took 58,353 ms. Isolated bounded RSS was 224,690,176
bytes. The separate stage pass recorded 27.4 s aggregation/spooling,
14.8 s context, 2.8 s SQL/transfer, 1.5 s construction, 0.03 s selection
and 8.8 s enumeration and serialization combined. This run had one sample.

The [100k full run](../benchmarks/draw-1608/sqlite-100000-v2-batched-isolated-rss.json)
used a 30,000 MiB estimated budget and had one sample at its recorded
revision. Its isolated RSS was 320,274,432 bytes. The
[partitioned run](../benchmarks/draw-1608/sqlite-100k-partitions-summary.json)
also reconciled 100,000 identities in 128-hand partitions. These runs
used earlier revisions and different cache conditions. The RSS figures
do not establish a controlled growth curve. The current disk estimate
for a full 100k run is roughly 26.3 GB. Check capacity before starting.

~~~sh
python tools/benchmark_draw_stream.py --hands 10000 --max-hands 10000 --estimated-disk-budget-mib 3000 --import-batch-size 128 --bounded-only --stages --isolated-rss --cache cold --runs 1 --warmups 0
~~~

## Reproduction

Use a disposable loopback server and an account permitted to create and drop
databases. Supply the password through `FPDB_BENCH_PASSWORD`. Replace PORT
and USER with the disposable server values.

```sh
python tools/benchmark_draw_server.py --backend mysql --host 127.0.0.1 --port PORT --user USER --hands 128 --runs 20 --latency-ms 0
python tools/benchmark_draw_server.py --backend mysql --host 127.0.0.1 --port PORT --user USER --hands 128 --runs 20 --latency-ms 1
python tools/benchmark_draw_server.py --backend mysql --host 127.0.0.1 --port PORT --user USER --hands 10000 --max-hands 10000 --profile-bounded --disk-budget-mib 4096
```
