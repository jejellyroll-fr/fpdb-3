"""Actor-specific postflop re-raise rights and source attribution."""

from dataclasses import replace

import pytest

from fpdb_3_legacy import derived_stats_postflop
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_raise_eligibility import _parsed_stats
from tests.test_wave2_postflop_raises import _hand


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


@pytest.mark.parametrize(("stack", "expected"), [("1.50", False), ("10", True)])
def test_persisted_three_bet_and_hud_cache(importer, fresh_db, tmp_path, stack, expected):
    path = tmp_path / "synthetic.txt"
    path.write_text(_hand(small_stack=stack), encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1

    def verify():
        cursor = fresh_db.get_cursor()
        try:
            for table in ("HandsPlayers", "HudCache"):
                cursor.execute(
                    f"SELECT t.street1_3BChance, t.street1_3BDone FROM {table} t "
                    "JOIN Players p ON p.id = t.playerId WHERE p.name = ?", ("Btn",)
                )
                chance, done = cursor.fetchone()
                assert bool(chance) is expected and not done
        finally:
            cursor.close()

    verify()
    fresh_db.rebuild_cache(None, None, "HudCache")
    verify()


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
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1

    def verify():
        cursor = fresh_db.get_cursor()
        try:
            for table in ("HandsPlayers", "HudCache"):
                cursor.execute(
                    f"SELECT t.street1_4BChance, t.street1_4BDone FROM {table} t "
                    "JOIN Players p ON p.id = t.playerId WHERE p.name = ?", ("Small",)
                )
                chance, done = cursor.fetchone()
                assert bool(chance) is expected and not done
        finally:
            cursor.close()

    verify()
    fresh_db.rebuild_cache(None, None, "HudCache")
    verify()
