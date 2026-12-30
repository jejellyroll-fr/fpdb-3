# Draw Research MySQL 8.4 profile · #1608

The [server benchmark](../../tools/benchmark_draw_server.py) now instruments
the dedicated connection used by bounded reports as well as the parent
connection. Without this, bounded reports can show zero statements and omit
injected latency. The worker trace test covers this path.

The [zero-delay](../benchmarks/draw-1608/mysql-128-delay-0.json) and
[one-millisecond-delay](../benchmarks/draw-1608/mysql-128-delay-1.json)
raw samples were collected at clean revision
`db9a5b49cc8016301892dc38946d4aacf1525253` on macOS ARM64,
Python 3.13.13 and MySQL 8.4.13. A private, temporary server and randomly
named databases were used. The application cache was cleared for each run.
OS and server caches were retained. All modes matched the SQLite logical
reference and persisted hand identity checks.

| Delay | Mode | Median summary ms | p95 summary ms | SELECTs |
| ---: | --- | ---: | ---: | ---: |
| 0 | Bounded, automatic | 581.4 | 607.9 | 11 |
| 0 | Bounded, individual | 686.1 | 698.8 | 643 |
| 0 | Materialized, automatic | 467.1 | 484.2 | 9 |
| 0 | Materialized, individual | 608.3 | 627.5 | 1,025 |
| 1 ms | Bounded, automatic | 607.7 | 629.3 | 11 |
| 1 ms | Bounded, individual | 1,670.6 | 1,678.9 | 643 |
| 1 ms | Materialized, automatic | 482.6 | 500.3 | 9 |
| 1 ms | Materialized, individual | 2,570.7 | 2,660.0 | 1,025 |

Each p95 is nearest rank over 20 measured samples. The delay is injected per
execute or transaction call. It does not model a remote network. The raw
files also record transaction counts, rows, driver time, injected delay and
enumeration time. SHA-256 values are
`c0911fbe91831e3adba976d5e3d57448e55f68d0bcd095d69e288a925045e523` and
`71e8b090ef18494791534775571d054d6eb74d14496ffc7955c6ef31c47bbd3d`.

Run against a disposable loopback MySQL instance with a test account allowed
to create and drop databases. Supply its password through
`FPDB_BENCH_PASSWORD`.

```sh
python tools/benchmark_draw_server.py --backend mysql --host 127.0.0.1 --port PORT --user USER --hands 128 --runs 20 --seed 920 --latency-ms 0
python tools/benchmark_draw_server.py --backend mysql --host 127.0.0.1 --port PORT --user USER --hands 128 --runs 20 --seed 920 --latency-ms 1
```

These are 128-hand local measurements. Larger MySQL populations and remote
latency remain unmeasured.
