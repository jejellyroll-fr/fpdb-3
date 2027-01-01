# MariaDB Draw partition profile

Source revision `a37eb78e5d573b065f4eb3355215c04b9e85a97b`, clean checkout.
MariaDB 13.1.2, Python 3.11.16, macOS 27.0.1 arm64. The server was a
new private temporary instance on loopback. Its data directory and account
were removed after the run. No personal database was used.

The fixed seed is 920. Ten independent 1,000-hand partitions cover 10,000
distinct persisted hands, 186,349 action IDs and 63,086 decision contexts.
Every partition verified the expected hand identities, bounded/materialized
report digest equality and a separately imported SQLite portable digest.
The identity chain is `d13c0471f627b256bada189dc3c8abde20599634391d22694c47dcf40cc92d67`.

The bounded samples sum to 44.398 s to summary, 44.420 s to first page and
53.989 s to enumeration. CPU sums to 52.388 s. These are sums of independent
partition measurements, with one sample per partition. They cannot establish
a full-population latency or p95. Maximum process peak RSS across workers,
including setup, was 213,925,888 bytes. The separately collected stage sums
were 26.643 s aggregation/spooling, 13.492 s decision context, 9.533 s
enumeration/serialization, 2.779 s SQL/transfer, 1.314 s hand construction and
0.045 s selection. Stage measurements are separate from the bounded samples.
The bounded samples recorded 810 SELECT, 20 ROLLBACK, 10 SET and 10 START
statements in total. Timing is exploratory.

Raw data is in `docs/benchmarks/draw-1608/mariadb-partition-10k.jsonl`.
To reproduce against a fresh local disposable MariaDB instance, set
`FPDB_BENCH_PASSWORD` in the environment and run

```sh
python -m tools.benchmark_draw_server_partitions --backend mariadb \
  --host 127.0.0.1 --port PORT --user BENCH_USER --hands 10000 \
  --max-hands 10000 --partition-size 1000 --require-clean --stages
```

The account must be able to create and drop the tool's randomly named
databases. Each worker deletes only its own database. The tool checks the
temporary filesystem reserve before every partition. Full server-population
memory and latency remain unmeasured by this partition run. MySQL remains
unverified on a native MySQL server.

## 100,000-hand partition run

The same clean source revision `a37eb78e5d573b065f4eb3355215c04b9e85a97b`
completed 100 independent 1,000-hand partitions on MariaDB 13.1.2 with seed 920.
The run used a new private temporary server on loopback. Its data directory
and account were removed on exit. No personal database was used.

The partitions covered 100,000 distinct persisted hands, 1,866,228 action IDs
and 633,966 decision contexts. Every bounded result matched the materialized
digest and coverage. Each partition also passed the independent SQLite portable
reference check. The identity chain was
`c3e638ed298fd6c1c5b08f8904f15e20b9aa857464fd6c71453574c55d3d8624`.

The bounded samples summed to 468.838 s to summary, 468.998 s to first page,
568.178 s to enumeration and 548.435 s CPU. Median summary time per partition
was 4.543 s. Maximum bounded worker peak RSS was 217,186,304 bytes, including
setup. Maximum materialized worker peak RSS was 322,355,200 bytes. The bounded
samples recorded 8,100 SELECT, 200 ROLLBACK, 100 SET and 100 START statements.
The maximum buffered hand count was 128.

These are exploratory sums of independent samples taken while other work was
running. They do not measure a single 100,000-hand query, its p95 or its peak
memory. No stage timings were collected for this run. Native MySQL 8.4 remains
unverified. Raw samples are in
`docs/benchmarks/draw-1608/mariadb-partition-100k.jsonl`.

The reproduction command above also supports `--hands 100000 --max-hands 100000`
with `--partition-size 1000`. Omit `--stages` to match this run.
