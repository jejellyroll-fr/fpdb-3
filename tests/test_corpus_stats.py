"""The corpus runner's stats stage (#384): the analytics-query battery.

With ``--stats`` (which implies ``--import-db``) the run's throwaway database
answers a curated battery of analytics queries, executed read-only, and the
report header records the per-query outcomes under ``stats`` only when the
flag is passed. Every name in the battery is drawn from the engine's own
vocabularies so it cannot drift; the curated filtered samples are guarded by
test here. These tests use inline corpora; the fixtures under
tests/fixtures/phh feed the corpus baseline and are never added to.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from tools.corpus import fetch
from tools.corpus import run as runner

ROOT = Path(__file__).resolve().parents[1]
PHH_FIXTURES = ROOT / "tests" / "fixtures" / "phh"
GOOD_HAND = (PHH_FIXTURES / "nl_holdem_heads_up.phh").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def registry():
    return fetch.load_registry()


def _local(registry, corpus_id: str, *sources: str) -> dict[str, fetch.Corpus]:
    """The registry with one checked-in entry pointed at other repository paths."""
    entries = dict(registry)
    entries[corpus_id] = replace(entries[corpus_id], source_urls=tuple(f"repository:{path}" for path in sources))
    return entries


def _one_hand_corpus(tmp_path, registry, name="one.phh", text=GOOD_HAND):
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    hands = tmp_path / "phh"
    hands.mkdir(exist_ok=True)
    (hands / name).write_text(text, encoding="utf-8")
    # --stats implies the import stage, which reads the repository's own
    # configuration from a throwaway copy: the fake repository needs one.
    shutil.copy(ROOT / "HUD_config.xml", tmp_path / "HUD_config.xml")
    return entries


def _raw_unopened_call_decisions(hand_text):
    """Independent fixture oracle: seat order that still owes a positive call."""
    seat_by_name = {
        name: int(seat) for seat, name in re.findall(r"^Seat (\d+): (.+?) \(\$[0-9.]+ in chips\)$", hand_text, re.M)
    }
    preflop = hand_text.split("*** FLOP ***", 1)[0]
    posts = {}
    lines = preflop.split("*** HOLE CARDS ***", 1)[0].splitlines()
    action_lines = preflop.split("*** HOLE CARDS ***", 1)[1].splitlines()
    for line in lines:
        match = re.match(r"^(.+): posts (?:small|big) blind \$([0-9.]+)", line)
        if match and match.group(1) in seat_by_name:
            posts[match.group(1)] = float(match.group(2))
    price = max(posts.values(), default=0.0)
    eligible, limp_seat, entered = [], None, False
    for line in action_lines:
        name, action = _named_action(line)
        if name not in seat_by_name or action is None or action.startswith("posts "):
            continue
        can_call = price > posts.get(name, 0.0) and seat_by_name[name] not in eligible
        seat = seat_by_name[name]
        kind = _preflop_kind(action)
        if kind in {"pass", "call", "raise"} and not entered and can_call:
            eligible.append(seat)
            if kind == "call":
                limp_seat = seat
        if kind in {"call", "raise"}:
            entered = True
    return eligible, limp_seat


def _named_action(line):
    return tuple(line.split(": ", 1)) if ": " in line else (None, None)


def _preflop_kind(action):
    if action.startswith(("checks", "folds")):
        return "pass"
    if action.startswith("calls "):
        return "call"
    if action.startswith(("raises ", "bets ")):
        return "raise"
    return None


def test_the_stats_stage_records_the_battery_in_the_header(tmp_path, registry):
    entries = _one_hand_corpus(tmp_path, registry)

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, stats=True)

    stats = report["stats"]
    totals = stats["totals"]
    assert totals["queries"] == len(stats["queries"]) > 0
    assert totals["ok"] + totals["error"] == totals["queries"]
    assert totals["error"] == 0  # the battery is vocabulary-drawn: nothing may fail on a clean import
    assert stats["invariants"]["checked_rows"] >= 0
    assert "by_position_before_rebuild" in stats["invariants"]
    assert "by_position_after_rebuild" in stats["invariants"]
    # The fixture can expose existing importer/cache contradictions; the
    # battery reports these explicitly instead of clamping or hiding them.
    assert all(
        finding["source"] in {"hud_cache", "hands_players", "attribution"}
        and finding["reason"]
        in {
            "done_exceeds_eligible",
            "negative_counter",
            "non_integer_counter",
            "missing_eligible",
            "missing_attribution",
            "duplicate_attribution",
        }
        for finding in stats["invariants"]["findings"]
    )
    for query in stats["queries"]:
        assert query["outcome"] == runner.STATS_OK
        assert isinstance(query["rows"], int)
    # --stats implies the import stage: the cases carry import outcomes too.
    (record,) = report["cases"]
    assert record["import"] == runner.IMPORT_OK


def test_stars_78_hand_fixture_reports_all_rows_and_cache_stages(registry):
    fixture = "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    report = runner.run(
        [runner.Selection("fpdb-native-fixtures", fixture)],
        registry=registry,
        repository=ROOT,
        stats=True,
    )

    assert len(report["cases"]) == 78
    assert all(case["import"] == runner.IMPORT_OK for case in report["cases"])
    invariants = report["stats"]["invariants"]
    assert invariants["checked_hand_player_rows"] == 417
    assert "by_position_before_rebuild" in invariants
    assert "by_position_after_rebuild" in invariants
    for stage in ("by_position_before_rebuild", "by_position_after_rebuild"):
        totals = invariants[stage]
        for metric, expected in (("open_limp", (32, 230)), ("gp_limp", (32, 230))):
            observed = tuple(
                sum(position.get(metric, {}).get(counter, 0) for position in totals.values())
                for counter in ("done", "eligible")
            )
            assert observed == expected, (stage, metric, observed)
        rfi_opportunities = sum(position.get("rfi", {}).get("eligible", 0) for position in totals.values())
        assert rfi_opportunities == 235, (stage, "rfi", rfi_opportunities)
    # This fixture is expected to expose the known source-counter defects.
    # Keep the findings privacy-safe and ensure they fail certification rather
    # than being hidden by an aggregate position total.
    assert all("handId" not in finding and "playerId" not in finding for finding in invariants["findings"])


def test_additional_bb_open_limp_decisions_are_derived_from_raw_ordered_actions():
    fixture = ROOT / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    source = fixture.read_text(encoding="utf-8")
    expected = {
        "35824123646": ([3], 3),
        "35824150484": ([4], None),
        "35824195938": ([3], 3),
        "35824693077": ([2, 4, 5, 6], 6),
        "35824834814": ([2, 4, 5], 5),
        "35825152132": ([1, 2, 4, 5], None),
    }
    for hand_id, decision in expected.items():
        segment = source.split(f"PokerStars Game #{hand_id}:", 1)[1].split("PokerStars Game #", 1)[0]
        assert _raw_unopened_call_decisions(segment) == decision, hand_id


def test_the_stats_stage_is_absent_without_the_flag(tmp_path, registry):
    entries = _one_hand_corpus(tmp_path, registry)

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path)

    assert "stats" not in report


def test_the_stats_stage_refuses_resume(tmp_path, capsys):
    partial = tmp_path / "partial.json"
    partial.write_text('{"format": "fpdb-corpus-checkpoint", "header": {}}\n', encoding="utf-8")

    assert runner.main(["--resume", str(partial), "--stats"]) == 2
    assert "--resume cannot be combined with --stats" in capsys.readouterr().err


def test_the_stats_battery_names_cannot_drift():
    """Every name the battery uses exists in the engine's own vocabularies."""
    from fpdb_3_legacy import analytics_definitions as definitions

    assert runner.STATS_COUNT_METRIC in definitions.KNOWN_METRICS
    for _name, metric, filters in runner.STATS_FILTERED_SAMPLES:
        assert metric in definitions.KNOWN_METRICS
        for filter_name in filters:
            assert filter_name in definitions.FILTERS


def test_the_stats_battery_records_a_failing_query_as_a_finding(tmp_path, registry, monkeypatch):
    """A query that fails is recorded with its reason; the battery completes."""
    from fpdb_3_legacy import analytics_profiling as profiling

    original = profiling.profile_analytics_query

    def failing(db, query, name=""):
        if name == "metric:hands":
            raise RuntimeError("simulated query failure")
        return original(db, query, name=name)

    monkeypatch.setattr(profiling, "profile_analytics_query", failing)
    entries = _one_hand_corpus(tmp_path, registry)

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, stats=True)

    stats = report["stats"]
    assert stats["totals"]["error"] == 1
    (failed,) = [query for query in stats["queries"] if query["outcome"] == runner.STATS_ERROR]
    assert failed["name"] == "metric:hands"
    assert "simulated query failure" in failed["detail"]


def test_the_stats_header_carries_no_timing(tmp_path, registry):
    """Elapsed belongs to the human summary only; the JSON stays deterministic."""
    entries = _one_hand_corpus(tmp_path, registry)

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, stats=True)

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                assert not any(word in key.lower() for word in ("time", "elapsed", "duration", "ms"))
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(report["stats"])


def test_position_totals_skip_malformed_counters_after_validator_reports_them():
    from tools.corpus.invariants import Invariant, validate_rows

    rule = Invariant("vpip", "street0VPI", "street0VPIChance")
    rows = [
        {"position": "SB", "street0VPI": "many", "street0VPIChance": 4},
        {"position": "SB", "street0VPI": 1, "street0VPIChance": 4},
    ]

    findings = validate_rows(rows, (rule,))
    totals = runner._position_totals(rows, (rule,))

    assert [finding.reason for finding in findings] == ["non_integer_counter"]
    assert totals == {"SB": {"vpip": {"done": 1, "eligible": 8}}}


def test_invariant_sql_projections_cover_every_registry_column():
    from tools.corpus.invariants import ATTRIBUTION_INVARIANTS, HANDSPLAYER_INVARIANTS, INVARIANTS

    handsplayers_required = {column for _, done, eligible in HANDSPLAYER_INVARIANTS for column in (done, eligible)}
    handsplayers_attribution = {
        column for _, done, eligible, _, _ in ATTRIBUTION_INVARIANTS for column in (done, eligible)
    }
    cache_required = {column for rule in INVARIANTS for column in (rule.done, rule.eligible)}

    assert handsplayers_required | handsplayers_attribution <= set(runner.HANDSPLAYER_INVARIANT_PROJECTION)
    assert cache_required <= set(runner.HUDCACHE_INVARIANT_PROJECTION)
    assert "street0OpenLimpChance" in runner.HANDSPLAYER_INVARIANT_PROJECTION


def test_invariant_extraction_distinguishes_omitted_projection_from_sql_null():
    import sqlite3

    omitted = tuple(name for name in runner.HANDSPLAYER_INVARIANT_PROJECTION if name != "street0OpenLimpChance")

    class Cursor:
        description = tuple((name,) for name in ("playerId", "hand_id", "site_id", *omitted))

        def execute(self, query):
            self.query = query

        def fetchall(self):
            return [(17, 29, 3, *([0] * len(omitted)))]

    cursor = Cursor()
    with pytest.raises(RuntimeError, match="street0OpenLimpChance"):
        runner._fetch_handsplayer_invariant_rows(cursor)

    class NullChanceCursor(Cursor):
        description = tuple(
            (name,) for name in ("playerId", "hand_id", "site_id", *runner.HANDSPLAYER_INVARIANT_PROJECTION)
        )

        def fetchall(self):
            values = [0] * len(runner.HANDSPLAYER_INVARIANT_PROJECTION)
            values[runner.HANDSPLAYER_INVARIANT_PROJECTION.index("street0OpenLimpChance")] = None
            return [(17, 29, 3, *values)]

    [row] = runner._fetch_handsplayer_invariant_rows(NullChanceCursor())
    assert row["street0OpenLimpChance"] is None
    assert row["group"] == 17 and row["hand_id"] == 29

    db = sqlite3.connect(":memory:")
    definitions = ", ".join(f"{column} INTEGER" for column in runner.HANDSPLAYER_INVARIANT_PROJECTION)
    db.execute(f"CREATE TABLE HandsPlayers (playerId INTEGER, handId INTEGER, {definitions})")
    db.execute("CREATE TABLE Hands (id INTEGER, gametypeId INTEGER)")
    db.execute("CREATE TABLE Gametypes (id INTEGER, siteId INTEGER)")
    db.execute("INSERT INTO Hands VALUES (29, 4)")
    db.execute("INSERT INTO Gametypes VALUES (4, 3)")
    values = {column: 0 for column in runner.HANDSPLAYER_INVARIANT_PROJECTION}
    values["street0OpenLimpChance"] = None
    columns = ", ".join(("playerId", "handId", *runner.HANDSPLAYER_INVARIANT_PROJECTION))
    marks = ", ".join("?" for _ in range(2 + len(runner.HANDSPLAYER_INVARIANT_PROJECTION)))
    db.execute(
        f"INSERT INTO HandsPlayers ({columns}) VALUES ({marks})",
        (17, 29, *(values[column] for column in runner.HANDSPLAYER_INVARIANT_PROJECTION)),
    )
    [extracted] = runner._fetch_handsplayer_invariant_rows(db.cursor())
    assert extracted["street0OpenLimpChance"] is None
    assert extracted["group"] == 17 and extracted["hand_id"] == 29 and extracted["site_id"] == 3


def test_attribution_uses_hud_hero_only_room_policy():
    rows = [
        {"hand_id": 1, "site_id": 24, "group": 7},
        {"hand_id": 1, "site_id": 24, "group": 8},
        {"hand_id": 2, "site_id": 24, "group": 8},
        {"hand_id": 3, "site_id": 1, "group": 9},
    ]
    assert runner._hud_attribution_rows(rows, {7}) == rows[:2] + rows[3:]


def test_the_stats_stage_schema_bump_is_recorded(tmp_path, registry):
    entries = _one_hand_corpus(tmp_path, registry)

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, stats=True)

    assert report["schema"] == runner.SCHEMA_VERSION == 6
    assert runner.REPORT_SCHEMAS == (1, 2, 3, 4, 5, 6)
    # A no-flag report of the previous schema still loads and compares.
    path = tmp_path / "v4.json"
    path.write_text(json.dumps({"schema": 4, "cases": []}), encoding="utf-8")
    assert runner.load_report(path)["schema"] == 4


def test_the_stats_battery_never_reads_user_packs(tmp_path, registry, monkeypatch):
    """The battery must depend only on checked-in definitions: user-installed
    stat packs live in the user's config directory, and reading them would make
    the report bytes machine-dependent — the runner's determinism contract
    forbids that (review finding on #1333)."""
    from fpdb_3_legacy import stat_packs

    def forbidden(*args, **kwargs):
        raise RuntimeError("user packs must not be read by the corpus runner")

    monkeypatch.setattr(stat_packs, "installed_definitions", forbidden)
    entries = _one_hand_corpus(tmp_path, registry)

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, stats=True)

    assert report["stats"]["totals"]["error"] == 0
    assert report["stats"]["totals"]["ok"] > 0


def test_stats_invariant_findings_fail_baseline_comparison():
    baseline = {"cases": [], "stats": {"queries": [], "totals": {"error": 0}, "invariants": {"findings": []}}}
    current = {
        "cases": [],
        "stats": {
            "queries": [],
            "totals": {"error": 0},
            "invariants": {
                "findings": [
                    {
                        "stage": "before_rebuild",
                        "source": "hud_cache",
                        "id": "1",
                        "invariant": "vpip",
                        "reason": "done_exceeds_eligible",
                    }
                ]
            },
        },
    }
    result = runner.compare(baseline, current)
    assert result.failed
    assert any(
        "stats invariant before_rebuild/hud_cache/vpip: done_exceeds_eligible" in line for line in result.regressions
    )


def test_stats_invariant_findings_fail_without_baseline(monkeypatch, capsys):
    monkeypatch.setattr(
        runner,
        "run",
        lambda *args, **kwargs: {
            "cases": [],
            "totals": {"cases": 0},
            "stats": {"invariants": {"findings": [{"reason": "done_exceeds_eligible"}]}},
        },
    )
    monkeypatch.setattr(runner, "summary_lines", lambda report: [])
    monkeypatch.setattr(runner, "_peak_memory_text", lambda: "test")
    assert runner.main(["--stats", "--corpus", "fpdb-phh-fixtures"]) == 1
    assert "statistical invariant findings" in capsys.readouterr().err
