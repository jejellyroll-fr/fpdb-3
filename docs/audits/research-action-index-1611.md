# Research action index pilot

Draw Research builds one index from the canonical normalized, eligible rows for
each hand. The index retains source rows, separates streets, and resolves a
cutoff using the hand, actor, street, street index and global action number.
Unknown or conflicting identities make subsequent cutoffs unavailable. Prefix
views share storage and exclude the current action. The index has no database
access or global cache and is released with the hand.

The pilot uses the existing situation producer and betting eligibility rules.
Other Research families remain on their existing paths. The index exposes
both hand and street prefixes for subsequent adoption.

Run the synthetic allocation comparison with
`python -m tools.benchmark_research_action_index`. On macOS ARM64 with Python
3.13.13, one run with tracemalloc reported the following peaks and CPU times.
The comparison retains all prefixes, as the Draw decision report does.

| Actions | Legacy peak | Indexed peak | Legacy CPU | Indexed CPU |
| --- | ---: | ---: | ---: | ---: |
| 30 | 10,856 B | 31,264 B | 0.000041 s | 0.000172 s |
| 1,500 | 9,245,548 B | 1,022,136 B | 0.004272 s | 0.007259 s |

The index has overhead for short histories and the measured CPU time was higher
in both cases. Long retained histories used less peak memory. These timings
are a microbenchmark and do not establish end-to-end throughput.

## Extended profiling

The benchmark now covers four streets with non-contiguous source numbers,
rotating actors, and distinct draw and betting actions. It checks prefix
contents at street boundaries and all cutoffs for the short workload.
Run `python -m tools.benchmark_research_action_index --sizes 30 1500 5000
--runs 5` (on one line). CPU medians are measured without tracing, and peak
allocations in a separate run. The two paths retain all prefixes.

One macOS ARM64 run with Python 3.11.16 produced the following results.
The longer histories are synthetic stress cases and do not represent typical
legal hands.

| Actions | Legacy CPU | Indexed CPU | Legacy peak | Indexed peak |
| ---: | ---: | ---: | ---: | ---: |
| 30 | 0.000013 s | 0.000106 s | 4,840 B | 17,152 B |
| 1,500 | 0.001516 s | 0.005015 s | 2,489,876 B | 871,068 B |
| 5,000 | 0.018870 s | 0.015037 s | 25,819,156 B | 3,202,308 B |

For persisted end-to-end measurements, run
`python -m tools.benchmark_wave9_draw_research --hands 1 10 40 --runs 3 --warmups 1 --memory`.
The isolated SQLite workload uses explicitly declared synthetic copies of a
repository fixture. The benchmark checks cold and warm report digests and
counts SQL statements. It does not certify the fixture's historical origin.
On the same host with SQLite 3.55.0:

| Hands | Decisions | Median elapsed | Peak traced | Warm SELECTs | Cold SELECTs |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 7 | 14.627 ms | 347,836 B | 9 | 10 |
| 10 | 70 | 195.272 ms | 1,609,871 B | 81 | 91 |
| 40 | 280 | 695.929 ms | 7,005,973 B | 10 | 10 |

These are complete Research runs, including selection, loading and
classification. The query counts reflect the automatic batch threshold.
The existing context benchmark also exercises real parsed Hold'em, Draw and
Stud fixtures with `python -m tools.benchmark_research_contexts --iterations 20`.
These measurements do not establish a production latency budget or certify
other database engines. Results vary with host load.

## Complete pipeline instrumentation

Run `python -m tools.benchmark_research_index_pipeline --hands 1 10 40 --runs 3 --memory`.
This uses the same isolated SQLite fixture and full Draw Research report as
the persisted benchmark. A separate instrumented pass counts SQL statements,
canonical row normalizations, normalization sorts and per-hand indexes.
Uninstrumented CPU and elapsed medians are followed by an optional allocation
pass. Every pass must produce the same report digest.

On macOS ARM64, Python 3.11.16 and SQLite 3.55.0, the following local run
produced these results. The workload repeats one 26-action hand with distinct
synthetic IDs.

| Hands | Decisions | SELECTs | Normalizations | Indexes | CPU ms | Elapsed ms | Peak traced bytes |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 7 | 10 | 3 | 1 | 4.722 | 4.724 | 346,364 |
| 10 | 70 | 91 | 30 | 10 | 45.349 | 45.418 | 1,606,407 |
| 40 | 280 | 10 | 120 | 40 | 176.880 | 177.148 | 6,693,373 |

Transition reporting now reuses the stats prepared during decision analysis.
The regression compares the complete report with the former preparation
path and verifies one fewer normalization per hand. The SELECT counts reflect
the loader threshold, with individual loads below it. The long synthetic
prefix benchmark above remains the separate stress test for retained prefixes.
These measurements do not certify a production latency budget.

## Shared decision prefixes and fold positions

The context producer now shares prefix storage for all variants and records
each player's first fold position once. A decision only sees folds strictly
before its own position. Without a named draw street, draw observation
collection skips the prefix scan.

Run `python -m tools.benchmark_research_contexts --iterations 5 --stress-actions 12 120 600`
to measure the parsed controls and synthetic repeated-check stress cases.
The stress cases do not represent legal betting sequences. On macOS ARM64
with Python 3.11.16, three untraced elapsed-time runs against revision
`7260909c1` gave the following medians. Peaks are from separate traced runs.
Decision keys and active opponents matched the baseline at every cutoff.

| Actions | Baseline ms | Current ms | Baseline peak KiB | Current peak KiB |
| ---: | ---: | ---: | ---: | ---: |
| 12 | 0.41 | 0.33 | 44.8 | 44.9 |
| 120 | 3.94 | 3.23 | 498.9 | 498.1 |
| 600 | 37.21 | 19.72 | 3,789.8 | 3,785.5 |

The 40-hand SQLite Draw pipeline produced the same report digest before and
after. Median CPU was 182.151 ms and 177.919 ms respectively, with traced
peaks of 7,439,901 B and 6,987,645 B. Both runs issued 10 SELECTs and built
40 indexes. The pipeline still performs 120 normalizations, so this does
not establish a single normalization per hand or a production latency budget.
## Longer persisted workload

At `7260909c1cf05bd6ad1fcc0b637fa08400baa7f5`, run on Apple M5,
16 GiB RAM, macOS 27.0.1 ARM64, Python 3.11.16 and SQLite 3.55.0:

```sh
python -m tools.benchmark_research_index_pipeline --hands 1 40 128 500 --runs 3 --memory
python -m tools.benchmark_research_action_index --sizes 30 1500 5000 --runs 5
```

The persisted run uses the repository Triple Draw fixture with distinct
synthetic IDs and an explicit test policy. Each hand has 26 source actions.
The instrumented pass counts SELECTs and index construction. CPU and elapsed
times are medians of three uninstrumented runs. Peak traced allocations are
measured in a separate pass. All passes require the same report digest.

| Hands | Decisions | SELECTs | Indexes | CPU ms | Elapsed ms | Peak traced bytes |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 7 | 10 | 1 | 5.116 | 5.114 | 347,196 |
| 40 | 280 | 10 | 40 | 195.052 | 195.019 | 7,186,573 |
| 128 | 896 | 10 | 128 | 634.917 | 635.257 | 22,578,453 |
| 500 | 3,500 | 37 | 500 | 2,652.850 | 2,656.025 | 82,918,693 |

Report SHA-256 values by hand count:

- 1: `f387dd70d7ba5341026cba34b703816f308c8c8fe9361dbc5a97279c0efc04ee`
- 40: `de0fb112e7641474b4a27295fb560dcd2c692e168749cbf4deb244e4aa08666d`
- 128: `ca61f1b7e1e8d01f2589f90e25f79320c2f03a9878f4452a75165d49b854cad7`
- 500: `664dd50cdc2466b692f3fe2019581a68dcb78c169d5ac9df12850c11700a92da`

The larger run builds one index and performs three normalizations per hand.
The batch loader increases SELECTs at 500 hands. Both CPU and traced memory
grow with the number of hands in this repeated-fixture workload. These results
do not establish a diverse-corpus or client/server budget. The separate
synthetic prefix benchmark above covers unusually long individual histories.

## 1,000 and 2,000 hand pipeline samples

The measurements below use the later shared-normalization path. Earlier
sections record the original three-normalizations-per-hand pipeline. The
current path normalizes once per hand and reuses the result.

Revision `e1317cc2c3b730220758098f6f6b11fd64721995` was measured on
macOS ARM64 with Python 3.12.14 and SQLite 3.53.1. The repeated synthetic
Triple Draw fixture contains 26 actions per hand. The instrumented pass
counted one index and three normalizations per hand.

| Hands | Decisions | SELECTs | Indexes | CPU ms | Elapsed ms | Peak traced bytes |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 7,000 | 73 | 1,000 | 4,051.476 | 4,056.636 | 161,541,217 |
| 2,000 | 14,000 | 145 | 2,000 | 8,363.686 | 8,389.275 | 321,655,985 |

Report digests were `5d8b838d0a324173a588c9af8bc8a0f125c1dca92d8845200409d4832936e97b`
and `c2de45cc40849920c1777c6e3732b029e33964094db761387e1b24b8be059db5`.
All passes matched their respective digest. These are single timing samples
collected while a separate PostgreSQL benchmark was running. They do not
establish a dedicated-runner latency budget.

```sh
python -m tools.benchmark_research_index_pipeline --hands 1000 2000 --runs 1 --memory
```

## Server comparison with 128 synthetic hands

The disposable SQL comparison imports the same declared synthetic fixture into
each engine and checks the complete report digest and coverage against SQLite.
It also checks the number of indexes and records SQL, normalization counts,
CPU, elapsed time and traced allocations. Configure the isolated servers with
`FPDB_W2_SQL_CONFIG` as described by `tests/helpers/disposable_repair_sql.py`,
then run the following command.

```sh
FPDB_REQUIRE_REPAIR_SQL=1 FPDB_1611_PROFILE_HANDS=128 \
  FPDB_1611_PROFILE_RUNS=3 FPDB_1611_PROFILE_MEMORY=1 \
  python -m pytest -q -s tests/test_research_pipeline_sql_1611.py
```

One local macOS ARM64 run measured 896 decisions per engine. CPU and elapsed
times are medians of three uninstrumented runs. Peak allocations come from a
separate traced run. SQL counts include statements issued through the database
cursor during the instrumented pass.

| Engine | SELECTs | Indexes | CPU ms | Elapsed ms | Peak traced bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| SQLite | 10 | 128 | 470.829 | 472.181 | 22,627,089 |
| PostgreSQL | 10 | 128 | 444.758 | 453.708 | 23,340,717 |
| MySQL 8.4 | 10 | 128 | 469.732 | 488.321 | 23,348,276 |
| MariaDB | 10 | 128 | 465.403 | 475.247 | 23,348,148 |

All four engines produced report SHA-256
`94476600d8878247f4f78f5fd260704c20ca5862d4d6c832955d3d14d7c172da`.
Each pass performed 384 normalizations and built 128 indexes. CPU measures
the Python process and excludes database server CPU. These local repeated-fixture
results do not establish production latency or diverse-corpus throughput.

## Reuse of betting situations in the Draw report

The report now shares the canonical situations between decision contexts and
transition classification. Both consume the same eligible normalized rows.
The standalone transition lookup retains its independent calculation.

On macOS ARM64, Python 3.12.14, 128 synthetic hands produced 896 decisions.
Three uninstrumented runs were timed per engine. A separate traced run measured
peak allocations. The instrumented pass counted 256 normalizations, 128 indexes
and 10 SELECTs per engine. The previous path used 384 normalizations. The
complete report digest remained
`94476600d8878247f4f78f5fd260704c20ca5862d4d6c832955d3d14d7c172da`.

| Engine | CPU ms | Elapsed ms | Peak traced bytes |
| --- | ---: | ---: | ---: |
| SQLite | 479.956 | 483.025 | 22,604,801 |
| PostgreSQL | 454.468 | 464.671 | 23,339,021 |
| MySQL 8.4 | 521.799 | 543.479 | 23,346,672 |
| MariaDB | 469.186 | 481.279 | 23,346,544 |

These local repeated-fixture measurements exclude database server CPU and do
not establish a production latency budget. Reproduce with the disposable SQL
command above and `FPDB_1611_PROFILE_HANDS=128`,
`FPDB_1611_PROFILE_RUNS=3`, `FPDB_1611_PROFILE_MEMORY=1`.

## Repeated isolated SQLite measurements

The benchmark now disables HUD notifications before importing its synthetic
fixture copies. A regression test rejects any attempt to create a HUD sender.
On macOS ARM64, Python 3.12.14 and SQLite 3.53.1, three uninstrumented runs
were timed after the counted pass. A separate traced run measured allocations.
Every run matched the report digest. The host was shared and no dedicated
latency budget is inferred.

| Hands | Decisions | SELECTs | Indexes | Normalizations | CPU ms | Elapsed ms | Peak traced bytes |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 7,000 | 73 | 1,000 | 1,000 | 4,145.306 | 4,146.669 | 161,411,890 |
| 2,000 | 14,000 | 145 | 2,000 | 2,000 | 8,563.364 | 8,566.259 | 321,646,386 |

The report digests match the earlier 1,000 and 2,000 hand samples above.
The corpus repeats one repository fixture with distinct synthetic identifiers.
It cannot establish diverse-history throughput.

```sh
QT_QPA_PLATFORM=offscreen python -m tools.benchmark_research_index_pipeline \
  --hands 1000 2000 --runs 3 --memory
```
