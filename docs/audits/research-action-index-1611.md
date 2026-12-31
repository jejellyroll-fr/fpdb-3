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
