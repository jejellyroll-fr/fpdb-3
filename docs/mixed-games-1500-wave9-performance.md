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

Python 3.12.14, SQLite 3.53.1, macOS. Timings are local wall-clock measurements without SQL or allocation tracing. The separate memory pass uses `tracemalloc`. Cold counts include the first game-information read. Stage timings are a separate instrumented pass. SQLite executes only SELECTs in the measured request.

| Hands | Cold SELECT individual / automatic | Median ms individual / automatic | p95 ms individual / automatic | Peak traced bytes individual / automatic |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 9 / 9 | 2.744 / 2.440 | 2.878 / 2.577 | 296,759 / 296,759 |
| 10 | 81 / 81 | 28.893 / 21.889 | 31.489 / 102.585 | 972,972 / 972,972 |
| 40 | 321 / 9 | 106.888 / 90.850 | 128.867 / 112.074 | 3,908,784 / 4,429,619 |
| 100 | 801 / 9 | 226.571 / 246.819 | 227.576 / 284.087 | 10,011,876 / 11,232,135 |
| 1,000 | 8,001 / 65 | 2,431.864 / 2,672.031 | 2,574.165 / 2,949.280 | Not measured |

The table uses five separate repetitions and two warmups. The script also reports warm SELECT counts, which can differ due to the game-information cache. An interleaved comparison on the same database used nine repetitions and two warmups. At 100 hands the medians were 253.965 / 248.658 ms and p95 was 279.233 / 261.576 ms. At 1,000 hands the medians were 2,524.697 / 2,509.418 ms and p95 was 2,679.767 / 2,575.446 ms. Report hashes matched. The paired results indicate little change in local processing time. The separate runs show host-load variability, especially at 10 and 1,000 hands. Network latency is not represented. A 10,000-hand run was not attempted because the full ledger remains materialized in memory.

The loader is used only by Draw Research. Import and HUD refresh do not call it. Their existing regression suites are exercised separately. PostgreSQL additionally uses savepoints for batch reads and for optional individual fallbacks.

## Validation and limits

`tests/test_wave9_draw_batch.py` compares the complete report with the original single-hand loader over multiple batches, checks SQL counts and strict action prefixes, and verifies that a persisted action corruption is detected on the next request. The batch adapter falls back to original reads if a template cannot be applied. Live server parity must be verified separately on each supported database engine.


## Paired timing

For an interleaved comparison on the same isolated database, run
`python tools/benchmark_wave9_draw_research.py --paired --hands 100 1000 --runs 9 --warmups 2`.
The fixed seed randomizes loader order. Each repetition checks the complete
report hash. The benchmark always imports the active checkout and copies the
distributed example configuration into its temporary directory.

## Integration check for #1565

The tested recovery commit `bd757979894e2fb206d873900e5ce62d87991679`
on top of `f1e60ead` preserves the newer Draw evidence and
filtering code. Reproduce the following cold traces and paired report checks
on Linux with Python 3.12.16 and SQLite 3.55.0.

```sh
python tools/benchmark_wave9_draw_research.py --hands 39 40 127 128 129 --runs 1 --warmups 0
python tools/benchmark_wave9_draw_research.py --hands 39 40 127 128 129 --runs 1 --warmups 0 --paired
python -m pytest tests/test_wave9_draw_batch.py
```

| Hands | Cold SELECTs | Full report SHA-256, identical for both loaders |
| ---: | ---: | --- |
| 39 | 313 | `7c69c92367085405e70c04e7b2c5e4073247f2af02e269ba9e65440190446ff6` |
| 40 | 9 | `046eef14ea28c023c969dd0821661a3129c68ed4627723b90b8a2b7f7aa09afb` |
| 127 | 9 | `0f79afd2a0b338ff05bd4289a07333f71cbeefae57a995706f656a11ee4ecefd` |
| 128 | 9 | `32c9776665b5f83829008013e1941eebb59e3c3cee701bb01dd06eb56fa0af85` |
| 129 | 17 | `27655f094073cc89bc7cb470346e7ff42b406a2fa029052e98d7f0c9a859388f` |

The automatic path uses one selection and eight reads per batch from 40 hands.
At 40 hands the regression test changes one persisted street action number,
commits it, and checks that the next request rejects that hand including the
edited decision. The other 39 ledgers remain identical. Restoring the row
restores the full result. Each of the three requests uses nine SELECTs and
matches individual reconstruction. These single runs measure query counts
and equality. They do not establish a wall-clock speedup.
