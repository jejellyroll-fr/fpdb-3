# Research decision prefixes

Decision contexts now normalize the action rows once and pass those rows to
the situation walker. Street offsets are computed in one pass. Stud and Draw
share strict prefix views over the normalized rows. Hold’em and Omaha retain
list slices for their short prefixes.

The synthetic controls compare every returned prefix and street offset to
an independent linear scan and count normalization calls. Existing Draw
persistence controls now declare the synthetic source explicitly.

## Local measurements

On macOS arm64 with Python 3.11, three alternating baseline/candidate runs
used 100 iterations per fixture. Values are the median of the three run
medians for CPU milliseconds and the median traced peak bytes. Baseline
was development 61adf4adc. The machine was shared and these small fixtures
do not establish a production latency budget.

| Fixture | Actions | Baseline ms | Candidate ms | Baseline bytes | Candidate bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Hold’em cash | 17 | 0.684 | 0.972 | 68629 | 69525 |
| Five-card draw | 9 | 0.389 | 0.371 | 27933 | 28837 |
| Triple draw | 26 | 1.242 | 1.091 | 87188 | 88348 |
| Seven-card stud | 18 | 1.496 | 1.559 | 71301 | 72325 |

Run with

```bash
QT_QPA_PLATFORM=offscreen python -m tools.benchmark_research_contexts --iterations 100
```

The benchmark uses synthetic fixtures and no database queries. Longer
histories and end-to-end Research profiling remain outstanding.
