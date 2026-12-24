# Wave 9 cumulative benchmark

The benchmark compares the individual and automatic loaders on the same cumulative application code at `08327700c85b82eca17a6b7a1bac20826eb69413`. Both modes used identical synthetic imports and full report hashes matched at every size.

| Hands | Cold SELECT individual / automatic | Median ms individual / automatic | p95 ms individual / automatic | Peak traced bytes individual / automatic |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 9 / 9 | 2.338 / 2.257 | 2.481 / 2.382 | 296,743 / 296,743 |
| 10 | 81 / 81 | 21.021 / 21.012 | 21.183 / 21.107 | 972,972 / 972,972 |
| 40 | 321 / 9 | 86.102 / 86.422 | 93.68 / 93.102 | 3,908,784 / 4,429,619 |
| 100 | 801 / 9 | 213.979 / 221.145 | 214.76 / 268.501 | 10,011,876 / 11,232,135 |
| 1,000 | 8,001 / 65 | 2325.682 / 2306.096 | 2399.053 / 2441.974 | Not measured |

All timings use five repetitions and two warmups on macOS, Python 3.12.14 and SQLite 3.53.1. Allocation tracing is separate. At 1,000 hands the median differed by less than 1%, while p95 was about 1.8% higher. The 100-hand p95 and traced memory were higher in the automatic run. Small selections retain the individual loader. Network latency is not represented by these SQLite timings.

Run both modes with `tools/benchmark_wave9_draw_research.py` using `--loader individual` and `--loader automatic`. Use `--hands 1 10 40 100 --runs 5 --warmups 2 --memory` and `--hands 1000 --runs 5 --warmups 2`. The script emits full report hashes, statement counts and separately instrumented stage timings. A 10,000-hand run was not attempted because the full ledger is materialized in memory.
