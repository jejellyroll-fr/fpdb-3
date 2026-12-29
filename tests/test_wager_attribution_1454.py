"""Source-action controls for direct C-bet and intervening wager attribution."""

from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.cbet_responses import direct_cbet_situations
from fpdb_3_legacy.player_situations import _first_aggression_is_faced, enumerate_situations
from tests.test_raise_eligibility import _parsed_stats
from tests.test_wave2_cbet import _multiway_hand


@pytest.mark.parametrize("response", ["raise", "call"])
def test_wager_identity_and_first_response(response):
    _, stats = _parsed_stats(_multiway_hand(response))
    small, big = (next(s for s in stats.situations if s.action_no == n) for n in (10, 11))
    assert (small.facing_wager.action_no, small.facing_wager.player) == (9, "Btn")
    expected = (10, "Small") if response == "raise" else (9, "Btn")
    assert (big.facing_wager.action_no, big.facing_wager.player) == expected
    assert _first_aggression_is_faced(big) is (response == "call")
    direct = list(direct_cbet_situations(stats.situations, 1, "Btn"))
    assert [s.player for s in direct] == (["Small"] if response == "raise" else ["Small", "Big"])

    # An actor-only comparison would accept a later wager by the same bettor.
    later = replace(small.facing_wager, action_no=99)
    mutated = replace(small, facing_wager=later)
    assert mutated.facing_player == mutated.first_aggressor
    assert not _first_aggression_is_faced(mutated)


def test_duplicate_wager_source_is_unavailable():
    hand, stats = _parsed_stats(_multiway_hand("raise"))
    rows = [dict(r) for r in stats.getHandsActions().values()]
    next(r for r in rows if r["actionNo"] == 10)["actionNo"] = 9
    situations = enumerate_situations(hand, stats.getHandsPlayers(), rows)
    small = next(s for s in situations if s.player == "Small" and s.street == 1 and s.response == "raise")
    assert small.facing_wager is None
    assert not _first_aggression_is_faced(small)


def test_public_squeeze_then_four_bet_uses_intervening_source():
    path = (Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Flop/"
            "NLHE-6max-USD-0.05-0.10-200912.Allin-pre.txt")
    body = path.read_text(encoding="utf-8-sig", errors="replace")
    history = next("PokerStars Game #" + part for part in body.split("PokerStars Game #")[1:]
                   if part.startswith("37165169101:"))
    hand, stats = _parsed_stats(history)
    seats = {p[1]: p[0] for p in hand.players}
    situations = {s.action_no: s for s in stats.situations}
    assert [(n, situations[n].facing_wager.action_no, seats[situations[n].facing_wager.player])
            for n in (7, 9, 10)] == [(7, 3, 5), (9, 7, 3), (10, 9, 5)]
    assert not any(s.street > 0 for s in situations.values())


def test_earliest_bettor_mutation_is_detected(monkeypatch):
    from fpdb_3_legacy.player_situations import _SituationWalk

    original = _SituationWalk._record

    def keep_first_bettor(walk, row, word):
        original(walk, row, word)
        if walk.round.first_wager is not None:
            walk.round.last_wager = walk.round.first_wager

    monkeypatch.setattr(_SituationWalk, "_record", keep_first_bettor)
    _, stats = _parsed_stats(_multiway_hand("raise"))
    big = next(s for s in stats.situations if s.action_no == 11)
    with pytest.raises(AssertionError):
        assert (big.facing_wager.action_no, big.facing_wager.player) == (10, "Small")
    assert big.facing_wager.action_no == 9


def test_decision_context_preserves_wager_identity():
    from fpdb_3_legacy.player_situations import decision_contexts

    hand, stats = _parsed_stats(_multiway_hand("raise"))
    contexts = decision_contexts(hand, stats.getHandsPlayers(), stats.getHandsActions())
    big = next(c for c in contexts if c.action_no == 11)
    assert (big.facing_wager.street, big.facing_wager.action_no, big.facing_wager.player) == (1, 10, "Small")


def test_real_import_path_uses_shared_wager_bindings(monkeypatch):
    from fpdb_3_legacy import derived_stats_actions, derived_stats_postflop

    calls = []
    for module in (derived_stats_actions, derived_stats_postflop):
        original = module.direct_cbet_situations

        def capture(situations, street, aggressor, original=original, module=module):
            rows = list(original(situations, street, aggressor))
            calls.append((module.__name__, [(s.player, s.facing_wager.action_no) for s in rows]))
            return iter(rows)

        monkeypatch.setattr(module, "direct_cbet_situations", capture)
    _, stats = _parsed_stats(_multiway_hand("raise"))
    assert any("derived_stats_actions" in name and rows == [("Small", 9)] for name, rows in calls)
    assert any("derived_stats_postflop" in name and rows == [("Small", 9)] for name, rows in calls)
    assert stats.handsplayers["Big"].get("foldToStreet1CBChance") is False
