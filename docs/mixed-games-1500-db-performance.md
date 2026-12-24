# Wave 6 Research database and performance check

## Scope

The Draw Advantage Research service uses the existing `analytics_query.run_hand_ids` query compiler and reconstructs source hands through `hand_factory`. Wave 6 adds no database tables, columns, indexes, or SQL migrations. Metric classification and rule-version/round partitioning run in Python after the shared Research hand query.

Supported application backends are SQLite, PostgreSQL, and MySQL. The compiler tests cover backend placeholders and boolean SQL for the supported dialects. This campaign's end-to-end database tests use temporary SQLite only; no live PostgreSQL or MySQL server was available for a runtime integration check. `psycopg` and `pymysql` were importable in the test environment.

## SQLite microbenchmark

The reproducible microbenchmark imports the anonymized `tests/fixtures/hands/pokerstars/draw/5card_draw.txt` fixture into a new temporary SQLite database, warms `run_draw_advantage_research` 10 times, then records 200 calls with `time.perf_counter`. Both phases use one candidate hand, three decision contexts, the same explicit test rule profile, the same machine and `uv` environment.

| Phase | Revision | Calls | Candidate hands | Contexts | Rate rows | Median | p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Before Research integration | `cdaa7cc5c8ed7c6f575a7c276eefa4b3630a8876` | 200 | 1 | 3 | 5 | 0.668 ms | 0.867 ms |
| Integrated service candidate (before UI/docs-only commits) | `914836498746d318d9799805aa8825c3053ae169` | 200 | 1 | 3 | 7 | 0.752 ms | 1.010 ms |

Against the pre-integration revision above, median increased by 0.084 ms (12.6%) and p95 by 0.143 ms (16.5%). Against the intermediate Research integration observation (`0.693 ms` median / `0.829 ms` p95), this final run is higher by 8.5% / 21.8%. This tiny one-hand fixture is a functional-path microbenchmark, not a production workload estimate; the variation is too small to support a production-scale conclusion.

Reproduce the benchmark from either candidate worktree with:

```sh
uv run --extra test python - <<'PY'
import statistics
import time
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research

fixture = Path("tests/fixtures/hands/pokerstars/draw/5card_draw.txt").resolve()
with TemporaryDirectory(prefix="fpdb-wave6-benchmark-") as temp_dir:
    config = Config(file="HUD_config.xml")
    db_file = str(Path(temp_dir) / "bench.sqlite3")
    params = config.get_db_parameters()
    params.update({
        "db-host": "localhost", "db-server": "sqlite", "db-port": 5432,
        "db-name": db_file, "db-user": "test", "db-password": "test",
        "db-backend": 4, "db-databaseName": db_file, "db-path": "",
    })
    config.get_db_parameters = lambda: params
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    importer.addImportFile(str(fixture), "PokerStars")
    assert importer.runImport()[0] == 1
    profile = lambda _hand: DrawRuleProfile("bench-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)
    for _ in range(10):
        run_draw_advantage_research(db, {}, rule_profile_for_hand=profile)
    samples = []
    for _ in range(200):
        start = time.perf_counter()
        report = run_draw_advantage_research(db, {}, rule_profile_for_hand=profile)
        samples.append((time.perf_counter() - start) * 1000)
    ordered = sorted(samples)
    print({
        "iterations": len(samples),
        "median_ms": round(statistics.median(samples), 3),
        "p95_ms": round(ordered[189], 3),
        "candidate_hands": report.coverage["candidate_hands"],
        "decision_contexts": report.coverage["decision_contexts"],
        "rate_rows": len(report.rates),
    })
    db.disconnect()
PY
```

## Validation

- Wave 6 oracle, analytics, Draw Advantage, matrix, response metrics, Research persistence, Fixed Limit, and decision-context suite: **326 passed**, 627 warnings, 7.47 s.
- Common-family non-regression slice for VPIP/PFR/preflop, 3Bet/4Bet, fold/check-raise, steals, and eligibility: **175 passed**, 80 warnings, 3.33 s.
- Research Browser Qt suite: **54 passed**, 639 warnings, 7.72 s.
- The Research persistence test exercises first import, incremental import of another variant, repeated report reconstruction, duplicate reimport, and `HudCache` rebuild equivalence. The fixture uses an in-memory SQLite database, so process restart persistence was not exercised; the service reconstructs metrics from persisted hand/action history on each invocation and has no aggregate cache to restore.

The test slices overlap and must not be added into one aggregate pass count.

Commands (from the repository root):

```sh
uv run --extra test pytest -q tests/test_wave6_draw_advantage_oracle.py tests/test_draw_advantage.py tests/test_draw_advantage_matrix.py tests/test_draw_response_advantage.py tests/test_research_draw_advantage.py tests/test_analytics_query.py tests/test_draw_decision_analytics.py tests/test_fixed_limit_eligibility.py tests/test_fixed_limit_profiles.py tests/test_player_situations.py
uv run --extra test pytest -q tests/test_derived_stats_vpip.py tests/test_stats_new_preflop.py tests/test_stats_fold_checkraise.py tests/test_steal_opportunities.py tests/test_steal_eligible_responder.py tests/test_calc_check_call_raise.py tests/test_calc_3bet_postflop.py tests/test_calc_4bet_postflop.py tests/test_fixed_limit_eligibility.py
uv run --extra test pytest -q -m qt tests/qt/test_gui_research_browser.py
```

## Limits

The current service materializes the candidate hand ID list and reconstructed hand objects before analysis. Runtime and memory therefore grow with the selected history size, and each hand is rehydrated individually. No test or benchmark here covers a large database. A future large-history workload should measure peak memory and consider chunked hand loading/count aggregation while keeping the same decision-level oracle reconciliation.

No PT4 database, extractor, export, branch, or snapshot was accessed or changed.
