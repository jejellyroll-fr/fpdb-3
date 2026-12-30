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

## Reproduction

Use a disposable loopback server and an account permitted to create and drop
databases. Supply the password through `FPDB_BENCH_PASSWORD`. Replace PORT
and USER with the disposable server values.

```sh
python tools/benchmark_draw_server.py --backend mysql --host 127.0.0.1 --port PORT --user USER --hands 128 --runs 20 --latency-ms 0
python tools/benchmark_draw_server.py --backend mysql --host 127.0.0.1 --port PORT --user USER --hands 128 --runs 20 --latency-ms 1
python tools/benchmark_draw_server.py --backend mysql --host 127.0.0.1 --port PORT --user USER --hands 10000 --max-hands 10000 --profile-bounded --disk-budget-mib 4096
```
