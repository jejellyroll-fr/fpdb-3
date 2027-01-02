# Draw Research situation reuse

The transition path can reuse the situations prepared for decision analysis.
The benchmark compares it with the former path, which prepares them again.
It uses an independently written five-card Draw hand with distinct synthetic
IDs. It parses the hands before timing and makes no database queries.

Run `python -m tools.benchmark_research_situation_reuse --hands 1 40 128 --runs 3 --memory`.
Each path must produce the same complete report digest on every pass.
Normalization counts come from a separate instrumented pass. CPU medians
exclude instrumentation and allocation tracing, and peaks come from a separate
traced pass.

One macOS ARM64 run with Python 3.12.14 produced the following results.

| Hands | Decisions | Normalizations, previous / current | CPU ms, previous / current | Peak bytes, previous / current |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 21 | 2 / 1 | 1.240 / 1.293 | 107,089 / 108,145 |
| 40 | 840 | 80 / 40 | 42.427 / 38.079 | 3,949,128 / 3,947,208 |
| 128 | 2,688 | 256 / 128 | 137.111 / 120.163 | 12,627,784 / 12,620,896 |

This is a repeated synthetic in-memory workload. The measurements do not
establish persisted query counts, production latency, or performance on a
representative historical corpus. Host load and measurement order can affect
timings.
