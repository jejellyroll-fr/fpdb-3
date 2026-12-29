"""Negative controls for the corpus invariant SQL extraction path."""

import sqlite3

from tools.corpus import run
from tools.corpus.invariants import Invariant, compare_attribution, validate_rows


def test_swapped_sql_expressions_are_detected_after_extraction() -> None:
    db = sqlite3.connect(":memory:")
    columns = run.HANDSPLAYER_INVARIANT_PROJECTION
    db.execute(
        "CREATE TABLE HandsPlayers ("
        "playerId INTEGER, handId INTEGER, cnt_gp_limp INTEGER, cnt_gp_open_opp INTEGER, "
        "raiseFirstInChance INTEGER, raisedFirstIn INTEGER, stealChance INTEGER, stealDone INTEGER, "
        "street0Aggr INTEGER, street0AggrChance INTEGER, street0OpenLimp INTEGER, "
        "street0OpenLimpChance INTEGER, street0VPI INTEGER, street0VPIChance INTEGER, "
        "street0_3BChance INTEGER, street0_3BDone INTEGER, street0_4BChance INTEGER, "
        "street0_4BDone INTEGER, street0_SqueezeChance INTEGER, street0_SqueezeDone INTEGER)"
    )
    db.execute("CREATE TABLE Hands (id INTEGER, gametypeId INTEGER)")
    db.execute("CREATE TABLE Gametypes (id INTEGER, siteId INTEGER)")
    db.execute("INSERT INTO Hands VALUES (29, 4)")
    db.execute("INSERT INTO Gametypes VALUES (4, 3)")
    values = {column: 0 for column in columns}
    values["cnt_gp_limp"] = 1
    values["street0OpenLimpChance"] = 4
    db.execute(
        "INSERT INTO HandsPlayers (playerId, handId, cnt_gp_limp, cnt_gp_open_opp, raiseFirstInChance, "
        "raisedFirstIn, stealChance, stealDone, street0Aggr, street0AggrChance, street0OpenLimp, "
        "street0OpenLimpChance, street0VPI, street0VPIChance, street0_3BChance, street0_3BDone, "
        "street0_4BChance, street0_4BDone, street0_SqueezeChance, street0_SqueezeDone) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (17, 29, *(values[column] for column in columns)),
    )

    class SwappedCursor:
        """Keep result aliases fixed while swapping two selected SQL expressions."""

        def __init__(self, cursor):
            self.cursor = cursor

        def execute(self, query):
            done = "hp.cnt_gp_limp AS cnt_gp_limp"
            eligible = "hp.street0OpenLimpChance AS street0OpenLimpChance"
            query = query.replace(done, "hp.street0OpenLimpChance AS cnt_gp_limp")
            query = query.replace(eligible, "hp.cnt_gp_limp AS street0OpenLimpChance")
            self.cursor.execute(query)

        @property
        def description(self):
            return self.cursor.description

        def fetchall(self):
            return self.cursor.fetchall()

    [row] = run._fetch_handsplayer_invariant_rows(SwappedCursor(db.cursor()))
    findings = validate_rows((row,), (Invariant("gp_limp", "cnt_gp_limp", "street0OpenLimpChance"),))
    assert [(finding.invariant, finding.reason) for finding in findings] == [("gp_limp", "done_exceeds_eligible")]


def test_missing_sql_projection_is_not_treated_as_historical_null() -> None:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE sample (street0VPI INTEGER)")
    db.execute("INSERT INTO sample VALUES (1)")
    cursor = db.execute("SELECT street0VPI FROM sample")

    try:
        run._named_projection_rows(cursor, ("street0VPI", "street0VPIChance"))
    except RuntimeError as error:
        assert str(error) == "invariant SQL projection missing columns: street0VPIChance"
    else:
        raise AssertionError("an omitted denominator projection must fail certification")


def test_compensating_player_errors_do_not_pass_aggregate_attribution() -> None:
    # Totals match (one event on each side), but the event moved from player A to B.
    detail = [
        {"id": "row-a", "group": "A", "event": 1, "eligible": 1},
        {"id": "row-b", "group": "B", "event": 0, "eligible": 1},
    ]
    cache = [
        {"id": "cache-a", "group": "A", "event": 0, "eligible": 1},
        {"id": "cache-b", "group": "B", "event": 1, "eligible": 1},
    ]
    assert sum(row["event"] for row in detail) == sum(row["event"] for row in cache)

    findings = compare_attribution(detail, cache, (("event", "event", "eligible", "event", "eligible"),))

    assert [finding.reason for finding in findings] == ["missing_attribution", "duplicate_attribution"]


def test_unknown_attribution_is_not_a_measured_zero_or_a_partial_sum():
    detail = [{"group": 1, "done": 1, "eligible": 2}, {"group": 1, "done": None, "eligible": 1},
              {"group": 2, "done": None, "eligible": 0}]
    cache = [{"group": 1, "done": 0, "eligible": 3}, {"group": 2, "done": None, "eligible": 0}]
    findings = compare_attribution(detail, cache, (("event", "done", "eligible"),))
    assert [(f.row_id, f.invariant, f.reason) for f in findings] == [
        ("1", "event", "unavailable_detail_counter"),
        ("2", "event", "unavailable_detail_counter"),
        ("2", "event", "unavailable_cache_counter"),
    ]


def test_attribution_reuses_one_shot_inputs_for_all_metrics():
    detail = [{"group": 1, "a": 1, "b": 1, "c": 2}]
    cache = [{"group": 1, "a": 1, "b": 0, "c": 2}]
    mappings = (("first", "a", "c"), ("second", "b", "c"))
    findings = compare_attribution(iter(detail), iter(cache), iter(mappings))
    assert [(f.invariant, f.reason) for f in findings] == [("second", "missing_attribution")]
