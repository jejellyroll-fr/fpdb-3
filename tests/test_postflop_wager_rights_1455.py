"""Actor-specific postflop re-raise rights and source attribution."""

from dataclasses import replace

import pytest

from fpdb_3_legacy import derived_stats_postflop
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.helpers.declared_history import add_declared_fixture
from tests.test_raise_eligibility import _parsed_stats
from tests.test_wave2_postflop_raises import _hand


def _saved_player_stats(db, table, player):
    queries = {
        "HandsPlayers": "SELECT t.* FROM HandsPlayers t JOIN Players p ON p.id = t.playerId WHERE p.name = ?",
        "HudCache": "SELECT t.* FROM HudCache t JOIN Players p ON p.id = t.playerId WHERE p.name = ?",
    }
    cursor = db.get_cursor()
    try:
        cursor.execute(queries[table], (player,))
        return {column[0]: value for column, value in zip(cursor.description, cursor.fetchone(), strict=True)}
    finally:
        cursor.close()


@pytest.mark.parametrize(("street", "number"), [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
@pytest.mark.parametrize(("cold_stack", "eligible"), [("2.30", False), ("10", True)])
def test_four_bet_after_cold_call_and_all_in(street, number, cold_stack, eligible):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: calls $1.20
Btn: raises $0.80 to $2.00 and is all-in
Small: folds
Big: folds
Uncalled bet ($0.80) returned to Btn
Btn collected $4.90 from pot"""
    history = _hand(street=street, line=line, total="4.90", winner="Btn").replace(
        "Seat 1: Btn ($10", "Seat 1: Btn ($2.30"
    ).replace("Seat 3: Big ($10", f"Seat 3: Big (${cold_stack}")
    hand, stats = _parsed_stats(history)
    timeline = hand_decision_timeline(hand).decisions
    small = timeline[(street, 6)]
    assert small.facing_source_action is not None
    assert small.can_raise is eligible
    assert ("Big" in small.responders) is eligible
    assert stats.handsplayers["Small"][f"street{number}_4BChance"] is eligible
    assert stats.handsplayers["Small"][f"street{number}_4BDone"] is False
    assert stats.handsplayers["Small"][f"street{number}_FoldTo3BDone"] is True


def test_swapped_facing_wager_leaves_rights_unknown(monkeypatch):
    original = derived_stats_postflop.hand_decision_timeline

    def swapped(hand):
        timeline = original(hand)
        decisions = dict(timeline.decisions)
        key = ("FLOP", 5)
        decisions[key] = replace(decisions[key], facing_source_action=999)
        return replace(timeline, decisions=decisions)

    monkeypatch.setattr(derived_stats_postflop, "hand_decision_timeline", swapped)
    _, stats = _parsed_stats(_hand())
    assert stats.handsplayers["Btn"]["street1_3BChance"] is None
    assert stats.handsplayers["Btn"]["street1_3BDone"] is None
    assert stats.handsplayers["Small"]["street1CheckRaiseDoneV2"]


def test_fold_requires_the_same_actor_and_street():
    from types import SimpleNamespace

    wager = SimpleNamespace(action_no=12, player="Small", street=1)
    situation = SimpleNamespace(player="Btn", street=1, facing_wager=wager)
    for changed in (SimpleNamespace(player="Other", street=1, facing_wager=wager),
                    SimpleNamespace(player="Btn", street=2, facing_wager=wager)):
        stats = {}
        derived_stats_postflop._record_postflop_fold(stats, "chance", "done", "folds", changed, 12, "Small", "Btn")
        assert stats == {"chance": None, "done": None}
    stats = {}
    derived_stats_postflop._record_postflop_fold(stats, "chance", "done", "folds", situation, 12, "Small", "Btn")
    assert stats == {"chance": True, "done": True}


def test_raise_uses_verified_source_seats():
    hand, stats = _parsed_stats(_hand())
    seats = {row[1]: row[0] for row in hand._source_seats}
    seats["Btn"], seats["Small"] = seats["Small"], seats["Btn"]
    hand._verified_source_seats = seats
    decision = hand_decision_timeline(hand).decisions[("FLOP", 5)]
    assert decision.can_raise is not None
    situations = derived_stats_postflop._source_situation_index(stats.situations)
    assert derived_stats_postflop._bound_postflop_raise(
        hand, decision, [], decision.player, tuple(seats), None, situations
    ) is decision.can_raise


@pytest.mark.parametrize(("stack", "expected"), [("1.50", False), ("10", True)])
@pytest.mark.parametrize("street,number", [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
def test_persisted_three_bet_and_hud_cache(importer, fresh_db, tmp_path, stack, expected, street, number):
    path = tmp_path / "synthetic.txt"
    path.write_text(_hand(small_stack=stack, street=street), encoding="utf-8")
    add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] == 1

    def verify():
        for table in ("HandsPlayers", "HudCache"):
            btn = _saved_player_stats(fresh_db, table, "Btn")
            small = _saved_player_stats(fresh_db, table, "Small")
            assert bool(btn[f"street{number}_3BChance"]) is expected and not btn[f"street{number}_3BDone"]
            assert not btn[f"street{number}_FoldTo3BChance"] and not btn[f"street{number}_FoldTo3BDone"]
            assert small[f"street{number}CheckRaiseDoneV2"]

    verify()
    fresh_db.rebuild_cache(None, None, "HudCache")
    verify()


@pytest.mark.parametrize("street,number", [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
def test_short_raise_does_not_reopen_with_live_side_pot_opponent(street, number):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.30 to $0.70 and is all-in
Big: calls $0.70
Btn: calls $0.30
Btn collected $3.00 from pot"""
    _, stats = _parsed_stats(_hand(street=street, line=line, total="3.00", winner="Btn").replace(
        "Seat 2: Small ($10", "Seat 2: Small ($1"
    ))
    assert not stats.handsplayers["Btn"][f"street{number}_3BChance"]
    assert stats.handsplayers["Small"][f"street{number}CheckRaiseDoneV2"]


@pytest.mark.parametrize("street,number", [("FLOP", 1), ("TURN", 2), ("RIVER", 3)])
def test_persisted_direct_fold_to_three_bet(importer, fresh_db, tmp_path, street, number):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: folds
Btn: raises $0.80 to $2.00
Small: folds
Uncalled bet ($0.80) returned to Btn
Btn collected $3.30 from pot"""
    path = tmp_path / "direct-fold.txt"
    path.write_text(_hand(street=street, line=line, total="3.30", winner="Btn"), encoding="utf-8")
    add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] == 1
    for rebuild in (False, True):
        if rebuild:
            fresh_db.rebuild_cache(None, None, "HudCache")
        for table in ("HandsPlayers", "HudCache"):
            small = _saved_player_stats(fresh_db, table, "Small")
            assert small[f"street{number}_FoldTo3BChance"] and small[f"street{number}_FoldTo3BDone"]


@pytest.mark.parametrize(("cold_stack", "expected"), [("2.30", False), ("10", True)])
def test_persisted_four_bet_after_cold_call(importer, fresh_db, tmp_path, cold_stack, expected):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: calls $1.20
Btn: raises $0.80 to $2.00 and is all-in
Small: folds
Big: folds
Uncalled bet ($0.80) returned to Btn
Btn collected $4.90 from pot"""
    history = _hand(line=line, total="4.90", winner="Btn").replace(
        "Seat 1: Btn ($10", "Seat 1: Btn ($2.30"
    ).replace("Seat 3: Big ($10", f"Seat 3: Big (${cold_stack}")
    path = tmp_path / "synthetic.txt"
    path.write_text(history, encoding="utf-8")
    add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] == 1

    def verify():
        cursor = fresh_db.get_cursor()
        try:
            for query in (
                "SELECT t.street1_4BChance, t.street1_4BDone FROM HandsPlayers t "
                "JOIN Players p ON p.id = t.playerId WHERE p.name = ?",
                "SELECT t.street1_4BChance, t.street1_4BDone FROM HudCache t "
                "JOIN Players p ON p.id = t.playerId WHERE p.name = ?",
            ):
                cursor.execute(query, ("Small",))
                chance, done = cursor.fetchone()
                assert bool(chance) is expected and not done
        finally:
            cursor.close()

    verify()
    fresh_db.rebuild_cache(None, None, "HudCache")
    verify()
