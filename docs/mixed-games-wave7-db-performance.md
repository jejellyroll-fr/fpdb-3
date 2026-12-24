# Wave 7 Draw Research database validation

## Scope and isolation

The Wave 7 database-validation addition consists of new tests, a benchmark script, and this report. Those tests and measurements use the repository's non-PT4 PokerStars draw fixtures. Each run creates a dedicated temporary SQLite database and overrides every Database connection parameter to that temporary path and the SQLite backend. The integrated PR candidate also contains production correctness fixes; their service, oracle and UI evidence is recorded in [the Wave 7 certification](mixed-games-1500-wave7-certification.md).

No PT4 files, databases, branches, or worktrees were read or accessed. No existing database service was started or stopped. PostgreSQL/MySQL runtime tests were skipped because no disposable isolated instance with verifiable namespace, user, port, and resource limits was available. Existing analytics query compiler tests still exercise SQLite, MySQL, and PostgreSQL placeholder dialects; that is SQL-generation evidence, not live database evidence.

## SQLite persistence test

`tests/test_wave7_research_db.py` imports eight synthetic copies of an anonymized 5-card draw fixture, each with a unique site hand number. It validates:

- Research selection by game and player filter;
- reconstructed player and source hand identity, with ledger and matrix decision IDs tied to `Hands.id` while `Hands.siteHandNo` remains visible as a separate external identifier;
- all seven metric rows and rate-to-ledger reconciliation;
- pairwise matrix hand IDs and one-to-many evidence rows;
- incremental import of a separate Triple Draw fixture;
- repeat report determinism after duplicate reimport and `HudCache` rebuild.

Command and result:

```sh
uv run --extra test pytest -q tests/test_wave7_research_db.py tests/test_research_draw_advantage.py tests/test_analytics_query.py tests/test_draw_advantage_matrix.py
# 97 passed, 650 warnings, 2.46 s
```

The test uses temporary in-memory SQLite through the repository's `fresh_db` fixture. It does not test process restart against a file-backed database; report values are rebuilt from persisted raw hand/action history on every request.

## Synthetic-corpus benchmark

The benchmark imports 40 unique copies of the non-PT4 5-card draw fixture into a disposable SQLite database, then runs the full Research service with an explicit test-only Fixed Limit profile. Both base and Wave 7 runs used Python 3.12.14, SQLite 3.53.1, 3 warmups, 20 measured runs, 40 hands, 120 decision contexts, seven rate rows, and two matrix rows.

| Candidate | Revision | Median | p95 |
| --- | --- | ---: | ---: |
| Wave 6/base | `be068cf1411db8768ec83dd4cb7eac019aada023` | 28.326 ms | 37.392 ms |
| Wave 7 | `codex/wave7-agent9` (tests/benchmark/docs only) | 27.002 ms | 35.203 ms |

The measured Wave 7 delta is -4.7% median and -5.9% p95. The benchmark-only database-validation addition makes no production changes; this small difference is local run noise rather than evidence of a throughput improvement. The 40-hand synthetic corpus is useful for repeatable comparison but does not estimate a user's full-history runtime or memory footprint.

Reproduce the candidate measurement from the Wave 7 repository root:

```sh
uv run --extra test python tools/benchmark_wave7_research.py --phase wave7 --hands 40 --warmups 3 --runs 20
```

To compare the same script and corpus against the base commit, create a detached base worktree and run the candidate script while using the base worktree as the project and fixture root:

```sh
git worktree add --detach /tmp/fpdb-wave7-base be068cf1411db8768ec83dd4cb7eac019aada023
cd /tmp/fpdb-wave7-base
uv run --extra test python /path/to/wave7/tools/benchmark_wave7_research.py --repo-root /tmp/fpdb-wave7-base --phase wave6-base --hands 40 --warmups 3 --runs 20
```

## Backend and residual limits

The end-to-end persistence evidence is SQLite only. Dialect compilation tests pass for MySQL and PostgreSQL but do not validate server-side plans, transactions, or driver behavior. No production aggregate cache or schema migration was introduced. The service still materializes all candidate hand IDs, reconstructed hand objects, and decisions; memory grows with the selected history size, and each selected hand is rehydrated individually. Large-history scaling remains an open measurement. After the decision-identity and source-provenance integration, the final targeted Research/Draw/analytics suite passed **500 tests with 7 skipped**; this broader suite supersedes the earlier 97-test slice above for the integrated candidate.

## Verdict

**SQLite GO for the tested fixture and service path.** No database issue was reproduced. **No claim of PostgreSQL/MySQL runtime support is made by this Wave 7 run**, and large-history throughput remains unmeasured.
