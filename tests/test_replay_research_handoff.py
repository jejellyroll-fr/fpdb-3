"""A replayed decision asked of Research, before its hand was dealt (#987).

The golden case is two databases with the same past and a different future: the
same session, and the same session with every hand after the replayed one
deleted. A Research question handed over from the replay must answer the same
rows, totals and hands on both, and none of those hands may have started at or
after the replayed one.
"""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import research_browser as rb
from fpdb_3_legacy.action_events import position_code
from fpdb_3_legacy.analytics_query import Cutoff, Query, compile_hand_ids, compile_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hud_day import parse_time
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.replay_context import KIND_DECISION, KIND_FORCED, PHASE_PRE_ACTION, NextAction, SeatContext
from fpdb_3_legacy.replay_hud_stats import ReplayHudQuestion
from fpdb_3_legacy.replay_research_handoff import (
    CUTOFF_FILTER,
    HandoffRefused,
    ReplayOrigin,
    ResearchHandoff,
    bind_preset,
    handoff_for_frame,
    missing_filters,
)
from fpdb_3_legacy.research_labels import position_token
from tests.helpers.analytics_golden import build_config

SESSION = Path(__file__).resolve().parent.parent / (
    "regression-test-files/cash/GGPoker/Flop/PLO-6max-USD-0.50-1.00-202004.txt"
)


# -- the databases -------------------------------------------------------------


@pytest.fixture(scope="module")
def imported(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("replay_research_handoff")
    config = build_config(folder)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    importer.addImportFile(str(SESSION), "GGPoker")
    assert importer.runImport()[0] == 41
    db.commit()
    db.disconnect()
    return folder


def _open(source: Path, target: Path) -> Database:
    shutil.copytree(source, target)
    return Database(build_config(target))


def _busiest_player(db: Database) -> str:
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT p.name FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId"
        " GROUP BY p.name ORDER BY COUNT(*) DESC, p.name LIMIT 1"
    )
    return str(cursor.fetchone()[0])


def _hands_of(db: Database, player: str) -> list[tuple[int, datetime]]:
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT h.id, h.startTime FROM Hands h JOIN HandsPlayers hp ON hp.handId = h.id"
        " JOIN Players p ON p.id = hp.playerId WHERE p.name = ? ORDER BY h.startTime, h.id",
        (player,),
    )
    return [(int(hand), parse_time(start)) for hand, start in cursor.fetchall()]


def _delete_hands(db: Database, hand_ids: list[int]) -> None:
    """Remove hands from every table that names them."""
    cursor = db.get_cursor()
    statements = (
        "DELETE FROM ActionBubbleFactors WHERE handId = ?",
        "DELETE FROM HandsPlayers WHERE handId = ?",
        "DELETE FROM HandsActions WHERE handId = ?",
        "DELETE FROM HandsStove WHERE handId = ?",
        "DELETE FROM HandsShowdown WHERE handId = ?",
        "DELETE FROM HandsCashout WHERE handId = ?",
        "DELETE FROM HandsSituations WHERE handId = ?",
        "DELETE FROM HandStates WHERE handId = ?",
        "DELETE FROM PlayerAutoNotes WHERE handId = ?",
        "DELETE FROM AofDecisions WHERE handId = ?",
        "DELETE FROM HandBookmarks WHERE handId = ?",
        "DELETE FROM HandsPots WHERE handId = ?",
        "DELETE FROM BoardFeatures WHERE handId = ?",
        "DELETE FROM Boards WHERE handId = ?",
        "DELETE FROM RawHands WHERE handId = ?",
        "DELETE FROM HandExternalIds WHERE handId = ?",
        "DELETE FROM WinamaxStudEvidence WHERE handId = ?",
    )
    covered = {statement.split()[2] for statement in statements}
    cursor.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    tables = [row[0] for row in cursor.fetchall()]
    for table in tables:
        cursor.execute("SELECT name FROM pragma_table_info(?)", (table,))
        if "handId" in {row[0] for row in cursor.fetchall()}:
            assert table in covered, f"Missing hand cleanup for {table}"
    for statement in statements:
        cursor.executemany(statement, [(hand_id,) for hand_id in hand_ids])
    cursor.executemany("DELETE FROM Hands WHERE id = ?", [(hand_id,) for hand_id in hand_ids])
    db.commit()


def _replayed_hand(db: Database, hand_id: int) -> SimpleNamespace:
    """What the Replayer's loaded hand gives the handoff: its game, room and start."""
    info = db.get_gameinfo_from_hid(hand_id)
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT h.startTime, h.siteHandNo, g.maxSeats FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId"
        " WHERE h.id = ?",
        (hand_id,),
    )
    start, hand_no, max_seats = cursor.fetchone()
    return SimpleNamespace(
        gametype={**info, "maxSeats": max_seats},
        sitename=info["sitename"],
        startTime=parse_time(start),
        maxseats=max_seats,
        handid=hand_no,
        handid_selected=hand_id,
    )


def _context(
    hand_id: int,
    hand_no: str,
    actor: str,
    *,
    position: int | None = None,
    kind: str = KIND_DECISION,
    phase: str = PHASE_PRE_ACTION,
    street: str = "PREFLOP",
) -> SimpleNamespace:
    seat = SeatContext(name=actor, seat=1, position=position, is_hero=False, status="actor", stack=100, committed=0)
    action = NextAction(action_no=4, street=street, street_index=0, street_action_no=2, actor=actor, seat=1, kind=kind)
    return SimpleNamespace(
        phase=phase,
        next_action=action,
        db_hand_id=hand_id,
        site_hand_no=hand_no,
        frame_index=4,
        seat=lambda name: seat if name == actor else None,
        actor=actor,
    )


def _handoff(db: Database, hand_id: int, player: str, **context) -> ResearchHandoff:
    hand = _replayed_hand(db, hand_id)
    question = ReplayHudQuestion(hand_id=hand_id, cutoff=hand.startTime, num_seats=6, hud_params={})
    return handoff_for_frame(
        hand=hand,
        question=question,
        context=_context(hand_id, str(hand.handid), player, **context),
        window="window-a",
    )


@pytest.fixture
def futures(imported, tmp_path):
    """The session, and the same session with the hands after the replayed one deleted."""
    whole = _open(imported, tmp_path / "whole")
    player = _busiest_player(whole)
    hands = _hands_of(whole, player)
    target, cutoff = hands[len(hands) // 2]
    cursor = whole.get_cursor()
    cursor.execute("SELECT id, startTime FROM Hands")
    later = [int(hand) for hand, start in cursor.fetchall() if parse_time(start) >= cutoff and int(hand) != target]
    assert later, "the fixture needs hands after the replayed one"
    trimmed = _open(imported, tmp_path / "trimmed")
    _delete_hands(trimmed, later)
    yield SimpleNamespace(whole=whole, trimmed=trimmed, player=player, target=target, cutoff=cutoff)
    whole.disconnect()
    trimmed.disconnect()


def _start_times(db: Database, hand_ids: list[int]) -> list[datetime]:
    cursor = db.get_cursor()
    cursor.execute("SELECT id, startTime FROM Hands")
    wanted = set(hand_ids)
    return [parse_time(start) for hand_id, start in cursor.fetchall() if hand_id in wanted]


def _answer(db: Database, preset: dict) -> tuple:
    result = rb.execute_preset(db, preset)
    query = rb.preset_to_query(preset)
    everyone = rb.run_drill_down(db, query, limit=0)
    numerator = rb.run_drill_down(db, query, numerator_only=True, limit=0)
    return result.rows, result.total_opportunities, result.total_actions, everyone.hand_ids, numerator.hand_ids


# -- the golden case -----------------------------------------------------------


def test_the_same_past_gives_the_same_answer_whatever_came_after(futures) -> None:
    handoff = _handoff(futures.whole, futures.target, futures.player)
    question = bind_preset({"metric": "fold_frequency", "filters": {"street": "preflop"}}, handoff)

    whole = _answer(futures.whole, question)
    trimmed = _answer(futures.trimmed, question)
    assert whole == trimmed
    rows, decisions, folds, hands, folded = whole
    assert decisions > 0 and rows
    # Numerator against denominator: the folds are some of the decisions, and
    # their hands some of the hands; decisions and hands are never one count.
    assert 0 < folds <= decisions
    assert set(folded) <= set(hands)
    assert len(hands) <= decisions
    # Nothing at or after the replayed hand, and not the replayed hand itself.
    assert futures.target not in hands
    assert all(start < futures.cutoff for start in _start_times(futures.whole, hands))

    # The same question unbounded does see the future, so the check above means something.
    unbounded = {**question, "filters": {k: v for k, v in question["filters"].items() if k != CUTOFF_FILTER}}
    del unbounded["cutoff"]
    assert _answer(futures.whole, unbounded) != _answer(futures.trimmed, unbounded)


def test_the_opening_question_is_the_players_actions_in_the_spot(futures) -> None:
    handoff = _handoff(futures.whole, futures.target, futures.player)
    preset = handoff.preset()
    assert preset["metric"] == "opportunities"
    assert preset["group_by"] == ("action_taken",)
    assert preset["filters"]["identity"] == [["GGPoker", futures.player]]
    assert preset["filters"]["street"] == "preflop"
    assert preset["cutoff"] == rb.cutoff_to_preset(Cutoff(futures.cutoff))
    assert _answer(futures.whole, preset) == _answer(futures.trimmed, preset)


def test_the_filter_alone_bounds_the_paths_that_take_filters_only(futures) -> None:
    """The views and the drill-downs read ``filters``: ``hand_before`` is enough there."""
    handoff = _handoff(futures.whole, futures.target, futures.player)
    preset = handoff.preset()
    filters_only = {key: value for key, value in preset.items() if key != "cutoff"}
    assert _answer(futures.whole, filters_only) == _answer(futures.whole, preset)
    assert _answer(futures.whole, filters_only) == _answer(futures.trimmed, filters_only)


def test_one_alias_on_two_rooms_is_two_identities(futures) -> None:
    handoff = _handoff(futures.whole, futures.target, futures.player)
    elsewhere = bind_preset({"metric": "opportunities", "filters": {}}, handoff)
    elsewhere["filters"]["identity"] = [["PokerStars", futures.player]]
    assert rb.execute_preset(futures.whole, elsewhere).total_opportunities == 0
    assert rb.execute_preset(futures.whole, handoff.preset()).total_opportunities > 0


# -- the bound -----------------------------------------------------------------


def _bare_handoff(**population) -> ResearchHandoff:
    return ResearchHandoff(
        origin=ReplayOrigin("w", 7, "H7", 4, "villain", "PREFLOP", 4),
        cutoff=Cutoff(datetime(2026, 5, 1, 12, 0, 0)),
        site="Winamax",
        player="villain",
        population={"identity": [("Winamax", "villain")], "game": "holdem", **population},
        spot={"street": "preflop"},
    )


def test_a_bound_question_keeps_the_population_and_the_earlier_cutoff() -> None:
    handoff = _bare_handoff()
    wider = {
        "metric": "opportunities",
        "filters": {"game": "omahahi", "identity": [], CUTOFF_FILTER: "2030-01-01 00:00:00"},
    }
    bound = bind_preset(wider, handoff)
    assert bound["filters"]["game"] == "holdem"
    assert bound["filters"]["identity"] == [["Winamax", "villain"]]
    assert bound["filters"][CUTOFF_FILTER] == "2026-05-01 12:00:00"
    assert bound["cutoff"]["start_time"] == "2026-05-01 12:00:00"
    assert missing_filters(bound, handoff) == []

    earlier = bind_preset({"metric": "opportunities", "filters": {CUTOFF_FILTER: "2026-04-01 00:00:00"}}, handoff)
    assert earlier["filters"][CUTOFF_FILTER] == "2026-04-01 00:00:00"
    assert earlier["cutoff"]["start_time"] == "2026-04-01 00:00:00"
    assert missing_filters(earlier, handoff) == []

    cutoff_only = bind_preset({"metric": "opportunities", "filters": {},
                               "cutoff": {"start_time": "2026-03-01 00:00:00"}}, handoff)
    assert cutoff_only["filters"][CUTOFF_FILTER] == "2026-03-01 00:00:00"
    assert cutoff_only["cutoff"]["start_time"] == "2026-03-01 00:00:00"


def test_a_question_that_lost_part_of_the_population_is_caught() -> None:
    handoff = _bare_handoff()
    bound = bind_preset({"metric": "opportunities", "filters": {}}, handoff)
    lost = {**bound, "filters": {k: v for k, v in bound["filters"].items() if k != "identity"}}
    assert missing_filters(lost, handoff) == ["identity"]
    later = {**bound, "cutoff": {"start_time": "2027-01-01 00:00:00"}}
    assert missing_filters(later, handoff) == ["cutoff"]
    assert missing_filters({"metric": "opportunities", "filters": {}}, handoff) == [
        "identity",
        "game",
        CUTOFF_FILTER,
        "cutoff",
    ]


def test_the_cutoff_is_never_one_of_the_handoffs_own_filters() -> None:
    with pytest.raises(HandoffRefused):
        _bare_handoff(**{CUTOFF_FILTER: "2030-01-01 00:00:00"})


# -- the preset round trip -----------------------------------------------------


def test_a_bound_preset_survives_a_save_and_a_load(tmp_path) -> None:
    preset = _bare_handoff().preset()
    presets = rb.ResearchPresets(tmp_path)
    presets.save("before the hand", preset)
    loaded = presets.load()["before the hand"]
    assert loaded["cutoff"] == preset["cutoff"]
    assert loaded["filters"] == preset["filters"]
    assert rb.preset_to_query(loaded).cutoff == Cutoff(datetime(2026, 5, 1, 12, 0, 0))
    # An unbounded preset keeps its exact form.
    assert "cutoff" not in rb.validate_preset({"metric": "opportunities"})


def test_every_rebuilt_query_keeps_the_cutoff() -> None:
    query = rb.preset_to_query(_bare_handoff().preset())
    assert query.cutoff is not None
    assert rb.drill_query(query, {"position": 0}, numerator_only=True).cutoff == query.cutoff
    assert rb.drill_query(query, {}, numerator_only=False).cutoff == query.cutoff


@pytest.mark.parametrize(
    "cutoff",
    [{"start_time": "yesterday"}, {"start_time": "2026-05-01 12:00:00", "provenance": "hand_id"}, "2026-05-01"],
)
def test_a_cutoff_the_engine_cannot_compile_is_refused(cutoff) -> None:
    with pytest.raises(ValueError):
        rb.validate_preset({"metric": "opportunities", "cutoff": cutoff})


def test_a_measure_outside_the_engine_cannot_carry_a_cutoff() -> None:
    with pytest.raises(ValueError, match="cutoff"):
        rb.validate_preset({"metric": rb.DRAW_ADVANTAGE_METRIC, "cutoff": {"start_time": "2026-05-01 12:00:00"}})


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql"])
def test_the_bound_question_compiles_on_every_backend(backend) -> None:
    query = rb.preset_to_query(_bare_handoff().preset())
    placeholder = "?" if backend == "sqlite" else "%s"
    for compiled in (
        compile_query(query, placeholder, backend),
        compile_hand_ids(query, placeholder, backend, include_numerator=False),
    ):
        assert compiled.sql.count("H.startTime <") >= 2  # the field and the filter
        assert "2026-05-01 12:00:00" in compiled.params
    unbounded = compile_query(Query(metric="opportunities", filters={"street": "preflop"}), placeholder, backend)
    assert "H.startTime <" not in unbounded.sql


# -- what a frame cannot hand over ---------------------------------------------


def test_a_frame_with_no_decision_is_refused(futures) -> None:
    db, hand, player = futures.whole, futures.target, futures.player
    with pytest.raises(HandoffRefused):
        _handoff(db, hand, player, kind=KIND_FORCED)
    with pytest.raises(HandoffRefused):
        _handoff(db, hand, player, phase="street_start")
    replayed = _replayed_hand(db, hand)
    question = ReplayHudQuestion(hand_id=hand, cutoff=replayed.startTime)
    with pytest.raises(HandoffRefused):
        handoff_for_frame(hand=replayed, question=question, context=None, window="w")
    with pytest.raises(HandoffRefused):  # a frame of another hand
        handoff_for_frame(
            hand=replayed,
            question=question,
            context=_context(hand + 1, "x", player),
            window="w",
        )
    with pytest.raises(HandoffRefused):  # nobody of that name is seated
        context = _context(hand, "x", player)
        context.seat = lambda _name: None
        handoff_for_frame(hand=replayed, question=question, context=context, window="w")


def test_the_spot_is_the_seat_and_the_street_before_the_action(futures) -> None:
    db, hand, player = futures.whole, futures.target, futures.player
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT hp.position FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId"
        " WHERE hp.handId = ? AND p.name = ?",
        (hand, player),
    )
    position = position_code(cursor.fetchone()[0])
    handoff = _handoff(db, hand, player, position=position, street="FLOP")
    assert handoff.spot == {"street": "flop", "position": position_token(position)}
    assert isinstance(handoff.spot["position"], str)
    assert handoff.origin == ReplayOrigin("window-a", hand, handoff.origin.site_hand_no, 4, player, "FLOP", 4)
    assert CUTOFF_FILTER not in handoff.population


def test_a_limited_hud_window_is_carried_as_the_population_start(futures) -> None:
    db, hand, player = futures.whole, futures.target, futures.player
    replayed = _replayed_hand(db, hand)
    question = ReplayHudQuestion(hand_id=hand, cutoff=replayed.startTime, hud_params={"stat_range": "S"})
    handoff = handoff_for_frame(
        hand=replayed,
        question=question,
        context=_context(hand, "x", player),
        window="w",
    )
    assert handoff.population["date_from"] == question.window_start(hero=False).strftime("%Y-%m-%d %H:%M:%S")
    assert _handoff(db, hand, player).population.get("date_from") is None


def test_the_locked_population_reads_as_a_sentence() -> None:
    """The HUD's blind band and identity pair are shown as words, not as Python values."""
    summary = rb.describe_preset(
        {
            "metric": "opportunities",
            "filters": {
                "identity": [["GGPoker", "be54fa91"], ["PokerStars", "alt"]],
                "big_blind": [100 / 3, 300.0],
                "position": position_token(3),
            },
            "group_by": ["action_taken"],
        }
    )
    assert "be54fa91 on GGPoker or alt on PokerStars" in summary
    assert "33.33-300" in summary
    assert "[" not in summary and "33.333" not in summary
    assert "from LJ" in summary
    assert position_token(3) == "lj" and position_token(0) == "btn" and position_token(-2) == "bb"
    assert position_token(42) == 42
