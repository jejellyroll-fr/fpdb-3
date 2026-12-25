# Wave 10 performance

The ten-repeat benchmark used identical 20-hand inputs on macOS ARM64 with
Python 3.12.14 and fresh SQLite databases. The baseline was `468d6683` and the
measured cumulative revision was `522f7fcb`. These timings predate the final
filter fixes. They are small-corpus measurements and do not establish
production-scale performance.

| Measure | Baseline median / p95 ms | Wave 10 median / p95 ms | Median delta |
| --- | ---: | ---: | ---: |
| Import | 124.439 / 197.957 | 132.547 / 179.560 | +6.5% |
| Cache rebuild | 14.106 / 14.326 | 14.719 / 20.746 | +4.3% |
| Research cold | 11.007 / 14.324 | 12.003 / 29.709 | +9.0% |
| Research warm | 10.188 / 11.212 | 11.422 / 12.924 | +12.1% |
| HUD query | 0.442 / 1.428 | 0.451 / 1.359 | +2.0% |

Import throughput was 160.7 versus 150.9 hands/s. Peak process RSS was
160137216 versus 154927104 bytes. SQLite files were 1060864 bytes in both
runs. SQL execute counts were unchanged at 285 import, 49 cold Research,
43 warm Research, 5 rebuild and 1 HUD query. The warm Research increase was
about 1.2 ms. Profiling attributes extra work to draw-evidence validation.
Cold p95 is sensitive to outliers with ten observations.

Reproduce using [the benchmark](../tools/wave10_nonregression.py). Raw aggregate
results are in [baseline](wave10-qa/benchmark-baseline.json) and
[Wave 10](wave10-qa/benchmark-wave10.json). No large-corpus production verdict
is assigned.
