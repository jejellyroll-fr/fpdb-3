# Wave 9 Draw Research loading and performance

## Scope and implementation

The original path issues eight reads per cold hand, plus the decision selection query. The reads cover game information, the hero seat, players, hand metadata, actions, showdown, cashout and splash. A warm game-information cache reduces this to seven reads per hand.

The request-scoped loader buffers at most 128 hands of raw rows per query. It reuses the repository SQL templates with bound IDs, keeps rows grouped by database hand ID and preserves the original ordering. The existing hand factory and `Hand.select` still reconstruct and verify each hand. Unknown or unrecognized queries fall back to the original connection. PostgreSQL batch reads use a savepoint so a failed batch can fall back without leaving the transaction aborted. The loader keeps no process-wide cache.

Hands are reconstructed as the analysis consumes them. The action prefix is indexed once per street and sliced strictly before the decision action number. The report still retains decision contexts and ledger rows, so output memory grows with the selected population. This work does not change statistical definitions or persisted data.

## Reproducible SQLite benchmark

The benchmark imports copies of the repository's Triple Draw fixture with unique synthetic hand numbers into a new temporary SQLite database. It copies the repository configuration into that temporary directory and overrides the database connection. No personal database or PT4 material is used. It compares the full serialized report hash, including rates, ledger, matrix and coverage.

Run the following command from each worktree. For the control, use the absolute path to the benchmark script in the candidate worktree and set `PYTHONPATH=.` from the control root. The control is the same Wave 9 evidence and reconciliation code before the batch change.

```sh
PYTHONPATH=. uv run --extra test python tools/benchmark_wave9_draw_research.py --hands 1 10 40 100 --runs 5 --warmups 2 --memory
PYTHONPATH=. uv run --extra test python tools/benchmark_wave9_draw_research.py --hands 1000 --runs 2 --warmups 1
```

Python 3.12.14, SQLite 3.53.1, macOS. Timings are local wall-clock measurements, without SQL tracing or allocation tracing. The separate memory pass uses `tracemalloc`. The p95 is the nearest-rank observation, so the two-run p95 at 1,000 hands is the slower of two runs. Stage timings are a separate instrumented pass.

| Hands | Cold SELECT before | Cold SELECT after | Median before / after, ms | p95 before / after, ms | Peak traced before / after, bytes |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 9 | 9 | 2.170 / 2.387 | 2.263 / 2.565 | 294,911 / 328,344 |
| 10 | 81 | 9 | 19.593 / 21.756 | 20.034 / 22.513 | 2,913,110 / 1,116,063 |
| 40 | 321 | 9 | 87.775 / 84.181 | 101.646 / 90.474 | 11,822,232 / 4,431,515 |
| 100 | 801 | 9 | 224.594 / 206.823 | 235.308 / 214.600 | 29,867,280 / 11,265,239 |
| 1,000 | 8,001 | 65 | 2,319.892 / 2,164.412 | 2,381.176 / 2,187.149 | Not measured |

Warm control SELECT counts were 8, 71, 281, 701 and 7,001. Candidate counts were unchanged from cold. SQLite executes only SELECTs in the measured request. PostgreSQL additionally uses two savepoint statements per successful batch read. These statements are not included in the SQLite numbers.

At 1,000 hands the instrumented control spent 225.598 ms loading, 1,559.447 ms reconstructing and 525.383 ms in the remaining work. The candidate spent 231.578 ms loading, 1,425.908 ms reconstructing and 469.562 ms in the remaining work. These are single passes. All five report hashes matched between control and candidate.

The 1 and 10 hand SQLite cases were about 10–11% slower in median, roughly 0.2–2.2 ms in absolute terms. At 40, 100 and 1,000 hands the measured medians were approximately 4%, 8% and 7% faster. These results do not establish network database latency or production throughput. The benchmark repeats one hand structure. The 10,000 hand case was not run because the full ledger remains materialized and its memory cost grows with the population.

## Validation and limits

`tests/test_wave9_draw_batch.py` compares the complete report with the original single-hand loader over multiple batches, checks SQL counts and strict action prefixes, and verifies that a persisted action corruption is detected on the next request. The batch adapter falls back to original reads if a template cannot be applied. Live server parity must be verified separately on each supported database engine.
