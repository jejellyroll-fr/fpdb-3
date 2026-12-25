# Wave 9 cumulative benchmark

The benchmark compares the individual and automatic loaders on the same cumulative application code at `285fc95e70a98863936424d1a23b4933faa717e8`. Both modes used identical synthetic imports and full report hashes matched at every size.

| Hands | Cold SELECT individual / automatic | Median ms individual / automatic | p95 ms individual / automatic | Peak traced bytes individual / automatic |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 9 / 9 | 2.744 / 2.440 | 2.878 / 2.577 | 296,759 / 296,759 |
| 10 | 81 / 81 | 28.893 / 21.889 | 31.489 / 102.585 | 972,972 / 972,972 |
| 40 | 321 / 9 | 106.888 / 90.850 | 128.867 / 112.074 | 3,908,784 / 4,429,619 |
| 100 | 801 / 9 | 226.571 / 246.819 | 227.576 / 284.087 | 10,011,876 / 11,232,135 |
| 1,000 | 8,001 / 65 | 2,431.864 / 2,672.031 | 2,574.165 / 2,949.280 | Not measured |

The table uses five separate repetitions and two warmups on macOS, Python 3.12.14 and SQLite 3.53.1. Allocation tracing is separate. The cold counts include the first game-information read. An interleaved comparison on the same database used nine repetitions and two warmups. At 100 hands median individual / automatic was 253.965 / 248.658 ms and p95 was 279.233 / 261.576 ms. At 1,000 hands the median was 2,524.697 / 2,509.418 ms and p95 was 2,679.767 / 2,575.446 ms. Report hashes matched. Separate runs showed host-load variability. Small selections retain the individual loader. Network latency is not represented by these SQLite timings.

Run both modes with `tools/benchmark_wave9_draw_research.py` using `--loader individual` and `--loader automatic`. Use `--hands 1 10 40 100 --runs 5 --warmups 2 --memory` and `--hands 1000 --runs 5 --warmups 2`. The script emits full report hashes, statement counts and separately instrumented stage timings. Use `--paired --hands 100 1000 --runs 9 --warmups 2` for the interleaved comparison. A 10,000-hand run was not attempted because the full ledger is materialized in memory.

The batch holds at most 128 hands of raw rows. The separate traced peaks rose
by 520,835 bytes at 40 hands and 1,220,259 bytes at 100 hands. This bounded
allocation trades memory for fewer SQL round trips. The paired 100-hand p95
was 279.233 ms individually and 261.576 ms automatically. The 40-hand
threshold retains the individual path for smaller selections. Network latency
and large production ledgers remain outside this benchmark.

## Latest cumulative runtime

The runtime equivalent of cumulative revision `0e0c89e63aa10e080cc2cc60ab806a1fbecea2f1`
was measured with paired SQLite runs. Five repetitions after two warmups
gave individual / automatic median milliseconds of 2.297 / 2.235 (1 hand),
20.771 / 20.916 (10), 83.926 / 83.902 (40), 215.493 / 225.956 (100), and
2325.483 / 2414.186 (1000). A separate nine-repetition interleaved comparison
gave 221.880 / 217.497 at 100 and 2399.403 / 2441.061 at 1000.
The separate traced peaks were 4,151,064 / 4,678,851 bytes at 40 and
10,717,620 / 12,375,503 at 100. Full report hashes matched between loaders.
The 1000-hand result shows a small CPU cost on local SQLite, while reducing
cold SELECTs from 8001 to 65. Network latency was not measured.
