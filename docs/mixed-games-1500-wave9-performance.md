# Wave 9 Draw Research loading and performance

## Scope and implementation

The original path issues eight reads per cold hand, plus the decision selection query. The reads cover game information, the hero seat, players, hand metadata, actions, showdown, cashout and splash. A warm game-information cache reduces this to seven reads per hand.

The request-scoped loader buffers at most 128 hands of raw rows per query. It reuses the repository SQL templates with bound IDs, keeps rows grouped by database hand ID and preserves the original ordering. The existing hand factory and `Hand.select` still reconstruct and verify each hand. Unknown or unrecognized queries fall back to the original connection. PostgreSQL batch reads use a savepoint so a failed batch can fall back without leaving the transaction aborted. The loader keeps no process-wide cache.

Hands are reconstructed as the analysis consumes them. The action prefix is indexed once per street and sliced strictly before the decision action number. The report still retains decision contexts and ledger rows, so output memory grows with the selected population. This work does not change statistical definitions or persisted data.

## Reproducible SQLite benchmark

The script imports copies of the repository's Triple Draw fixture with unique synthetic hand numbers into a new temporary SQLite database. It copies the repository configuration into that temporary directory and overrides the database connection. No personal database or PT4 material is used.

The control is the original individual hand factory selected with `--loader individual`. The candidate uses `--loader automatic`, which retains the individual path below 40 hands and batches larger populations. Both modes use the same statistical code and inputs on the same revision. The control repository baseline for the campaign is `172611153b3f503486975943de7e92b2577ce270`. This comparison isolates loading rather than all Wave 9 statistical changes.

Run from the candidate worktree for each mode.

```sh
PYTHONPATH=. uv run --extra test python tools/benchmark_wave9_draw_research.py --loader individual --hands 1 10 40 100 --runs 5 --warmups 2 --memory
PYTHONPATH=. uv run --extra test python tools/benchmark_wave9_draw_research.py --loader automatic --hands 1 10 40 100 --runs 5 --warmups 2 --memory
PYTHONPATH=. uv run --extra test python tools/benchmark_wave9_draw_research.py --loader individual --hands 1000 --runs 2 --warmups 1
PYTHONPATH=. uv run --extra test python tools/benchmark_wave9_draw_research.py --loader automatic --hands 1000 --runs 2 --warmups 1
```

Python 3.12.14, SQLite 3.53.1, macOS. Timings are local wall-clock measurements without SQL or allocation tracing. The separate memory pass uses `tracemalloc`. The p95 is the nearest-rank observation, so the two-run p95 at 1,000 hands is the slower of two runs. Stage timings are a separate instrumented pass. SQLite executes only SELECTs in the measured request.

| Hands | Cold SELECT individual / automatic | Median ms individual / automatic | p95 ms individual / automatic | Peak traced bytes individual / automatic | Identical report SHA-256 |
| ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 9 / 9 | 1.949 / 2.018 | 2.074 / 2.189 | 296,743 / 296,743 | `575de04d601a1dccbd5e3f944330e6a63d4e182154f7ea5b2999ada4bd26a1e3` |
| 10 | 81 / 81 | 18.195 / 18.235 | 18.466 / 18.366 | 891,500 / 891,500 | `321592172307d9cb439389a2814015ec29dddc9dbeb9d8279058ec86a2c337c6` |
| 40 | 321 / 9 | 72.693 / 73.325 | 86.311 / 81.486 | 3,562,272 / 4,084,931 | `ce8b83adb8e2c9fb1b077b54e136bc5e247f73d620d7eb346b4118633c77c0ec` |
| 100 | 801 / 9 | 186.419 / 185.057 | 194.057 / 192.246 | 9,234,412 / 10,523,631 | `0dc1770bc1fc5828d1fb77dcab454109e6e8f78158918f2e3344a2b740a7e3bf` |
| 1,000 | 8,001 / 65 | 2032.999 / 1961.607 | 2035.556 / 1977.809 | Not measured | `53494eebb9c2cfde495fdd0f85ce802018fe9a00beace1152bd7ef2cd9b40ef4` |

At 1,000 hands the instrumented individual path spent 230.304 ms loading, 1,432.381 ms reconstructing and 386.103 ms in the remaining work. The automatic path spent 218.469 ms loading, 1,394.204 ms reconstructing and 360.240 ms in the remaining work. These are single passes.

At 40 and 100 hands the medians were close, with higher traced peak memory on the batch path in this run. At 1,000 hands the median was approximately 3.5% faster. Below 40 hands the loader stays on the individual path. These results do not establish network database latency or production throughput. The benchmark repeats one hand structure. The 10,000 hand case was not run because the full ledger remains materialized and its memory cost grows with the population.

The loader is used only by Draw Research. Import and HUD refresh do not call it. Their existing regression suites are exercised separately. PostgreSQL additionally uses savepoints for batch reads and for optional individual fallbacks.

## Validation and limits

`tests/test_wave9_draw_batch.py` compares the complete report with the original single-hand loader over multiple batches, checks SQL counts and strict action prefixes, and verifies that a persisted action corruption is detected on the next request. The batch adapter falls back to original reads if a template cannot be applied. Live server parity must be verified separately on each supported database engine.


## Paired timing

For an interleaved comparison on the same isolated database, run
`python tools/benchmark_wave9_draw_research.py --paired --hands 100 1000 --runs 9 --warmups 2`.
The fixed seed randomizes loader order. Each repetition checks the complete
report hash. The benchmark always imports the active checkout and copies the
distributed example configuration into its temporary directory.
