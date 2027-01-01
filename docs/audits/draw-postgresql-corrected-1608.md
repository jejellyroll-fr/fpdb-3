# Corrected Draw Research PostgreSQL measurements · #1608

The [10k bounded profile](../benchmarks/draw-1608/postgresql-corrected-profile-10k.json)
and paired [0 ms](../benchmarks/draw-1608/postgresql-corrected-paired-0.json)
and [1 ms](../benchmarks/draw-1608/postgresql-corrected-paired-1.json)
samples used clean revision 15c9302d6e8c0aa2fe29917ed76bdae39b352e86.
The synthetic source was explicitly declared and all selected hand identities
were reconciled. The 128-hand paired runs also matched the SQLite logical
reference. PostgreSQL 16.16 ran in a new private Unix-socket cluster on
Apple M5 ARM64, macOS 27.0.1, Python 3.11.16. No existing database was used.

## Paired 128-hand samples

Application caches were cold for each mode, with OS and server caches retained.
Mode order was shuffled with seed 920. Each p95 is nearest rank over 20 samples.

| Delay ms | Mode | Median summary ms | p95 ms | SELECTs |
| --- | --- | ---: | ---: | ---: |
| 0 | bounded/automatic | 584.0 | 597.1 | 11 |
| 0 | bounded/individual | 608.1 | 631.7 | 643 |
| 0 | materialized/automatic | 470.7 | 482.0 | 10 |
| 0 | materialized/individual | 512.2 | 538.1 | 1153 |
| 1 | bounded/automatic | 579.6 | 597.7 | 11 |
| 1 | bounded/individual | 1530.8 | 1581.4 | 643 |
| 1 | materialized/automatic | 481.9 | 493.2 | 10 |
| 1 | materialized/individual | 2210.5 | 2220.9 | 1153 |

Delay is an injected sleep per execute or transaction. Actual sleep time is
recorded in each sample and can exceed the requested duration. This does not
measure remote network latency.

## Exploratory bounded 10k

One sample produced a 45,855 ms summary, 45,856 ms first page and 55,931 ms
enumeration. The report selected 10,000 hands, 186,349 action IDs and 63,086
decision contexts. Peak RSS including setup was 201,441,280 bytes and the
detail spool was 1,210,580,992 bytes. The separate stage pass recorded
28,450 ms aggregation/spooling, 14,128 ms decision context, 10,239 ms
enumeration/serialization, 1,493 ms hand construction, 908 ms SQL/transfer
and 55 ms selection. Aggregation/spooling was dominant. Python traced
allocations and repeated-run p95 were not measured for this size.

The estimated temporary space was 2,688,548,864 bytes under a 3000 MiB budget.
A combined 100k server run and native MySQL and MariaDB measurements on this
corrected population remain open. No production budget follows from one sample.

## Reproduction

Use a fresh disposable PostgreSQL cluster on a private socket. Set HOST to its
socket directory and PORT and USER to its local values.

~~~sh
python -m tools.benchmark_draw_server --backend postgresql --host "$HOST" --port "$PORT" --user "$USER" --hands 10000 --max-hands 10000 --profile-bounded --disk-budget-mib 3000
python -m tools.benchmark_draw_server --backend postgresql --host "$HOST" --port "$PORT" --user "$USER" --hands 128 --max-hands 128 --runs 20 --latency-ms 0
python -m tools.benchmark_draw_server --backend postgresql --host "$HOST" --port "$PORT" --user "$USER" --hands 128 --max-hands 128 --runs 20 --latency-ms 1
~~~

Supply a password through FPDB_BENCH_PASSWORD if required. The benchmark
creates and drops only its randomly named database.
