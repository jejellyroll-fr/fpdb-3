"""VPIP of a blind who folds preflop (#691, #1440).

A blind who called or raised has voluntarily put money in, whatever they do next. A
blind who only folds declined to: that is an opportunity not taken, not a hand to drop.
"""

from __future__ import annotations

from typing import Any

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats, _buildStatsInitializer


class _Hand:
    handid = "1"
    actionStreets = ["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"]
    gametype = {"category": "holdem", "base": "hold"}
    bombPot = 0

    def __init__(self, preflop: list[tuple]) -> None:
        self.actions = {
            "BLINDSANTES": [("sb", "small blind", 1), ("bb", "big blind", 2)],
            "PREFLOP": preflop,
        }


def _vpip(preflop: list[tuple]) -> tuple[dict[str, Any], Any]:
    derived = DerivedStats()
    derived.handsplayers = {name: _buildStatsInitializer() for name in ("utg", "sb", "bb")}
    derived.hands = {}
    derived.vpip(_Hand(preflop))
    stats = {name: (row["street0VPIChance"], row["street0VPI"]) for name, row in derived.handsplayers.items()}
    return stats, derived.hands["playersVpi"]


@pytest.mark.parametrize(
    ("label", "sb_action"),
    [
        ("completes the small blind, then folds to the raise", ("sb", "calls", 1, 2, False)),
        ("raises, then folds to the shove", ("sb", "raises", 4, 6, 2, False)),
    ],
)
def test_a_blind_who_put_money_in_keeps_vpip_after_folding(label, sb_action) -> None:
    stats, players_vpi = _vpip([("utg", "folds"), sb_action, ("bb", "raises", 20, 22, 2, True), ("sb", "folds")])

    assert stats["sb"] == (True, True), label
    assert stats["bb"] == (True, True)
    assert players_vpi == 2


def test_a_blind_who_only_folds_had_the_opportunity() -> None:
    stats, players_vpi = _vpip([("utg", "raises", 6, 6, 4, False), ("sb", "folds"), ("bb", "folds")])

    assert stats["sb"] == (True, False)
    assert stats["bb"] == (True, False)
    assert stats["utg"] == (True, True)
    assert players_vpi == 1


def test_a_small_blind_who_folds_half_the_time_reads_fifty_percent() -> None:
    # The report of #1440: with the folds left out, this read 1/1.
    folded, _ = _vpip([("utg", "raises", 6, 6, 4, False), ("sb", "folds"), ("bb", "folds")])
    called, _ = _vpip([("utg", "raises", 6, 6, 4, False), ("sb", "calls", 5, 6, False), ("bb", "folds")])

    assert (folded["sb"][0] + called["sb"][0], folded["sb"][1] + called["sb"][1]) == (2, 1)


def test_a_big_blind_who_checks_then_folds_later_streets_is_unchanged() -> None:
    stats, players_vpi = _vpip([("utg", "calls", 2, 2, False), ("sb", "calls", 1, 2, False), ("bb", "checks")])

    assert stats["bb"] == (True, False)
    assert players_vpi == 2


def test_a_returning_sat_out_big_blind_keeps_opportunities_when_checking() -> None:
    derived = DerivedStats()
    derived.handsplayers = {name: _buildStatsInitializer() for name in ("utg", "sb", "bb")}
    derived.handsplayers["bb"]["sitout"] = True
    derived.hands = {}

    derived.vpip(_Hand([("utg", "calls", 2, 2, False), ("sb", "calls", 1, 2, False), ("bb", "checks")]))

    assert derived.handsplayers["bb"]["street0VPIChance"] is True


@pytest.mark.parametrize("post", ["small blind", "big blind", "both", "ante"])
def test_a_player_all_in_from_posting_stays_out_of_the_opportunity(post) -> None:
    # The posts as Hand.addBlind and Hand.addAnte write them: player, type, amount, all-in.
    derived = DerivedStats()
    derived.handsplayers = {name: _buildStatsInitializer() for name in ("utg", "short", "bb")}
    derived.hands = {}
    hand = _Hand([("utg", "calls", 2, 2, False), ("bb", "checks")])
    hand.actions["BLINDSANTES"] = [("short", post, 1, True), ("bb", "big blind", 2, False)]
    derived.vpip(hand)

    row = derived.handsplayers["short"]
    assert (row["street0VPIChance"], row["street0VPI"], row["street0AggrChance"]) == (False, False, False)
    assert derived.handsplayers["bb"]["street0VPIChance"] is True


def test_a_blind_who_posts_with_chips_behind_keeps_the_opportunity() -> None:
    derived = DerivedStats()
    derived.handsplayers = {name: _buildStatsInitializer() for name in ("utg", "sb")}
    derived.hands = {}
    hand = _Hand([("utg", "calls", 2, 2, False), ("sb", "folds")])
    hand.actions["BLINDSANTES"] = [("sb", "small blind", 1, False)]
    derived.vpip(hand)

    assert derived.handsplayers["sb"]["street0VPIChance"] is True


def test_a_stud_completion_is_voluntary() -> None:
    stats, players_vpi = _vpip([("utg", "completes", 3, 2, 1, False), ("sb", "folds"), ("bb", "folds")])

    assert stats["utg"] == (True, True)
    assert players_vpi == 1


def test_a_bomb_pot_gives_nobody_an_opportunity() -> None:
    hand = _Hand([])
    setattr(hand, "bombPot", 1)  # the attribute is camelCase in the hand model
    derived = DerivedStats()
    derived.handsplayers = {name: _buildStatsInitializer() for name in ("utg", "sb", "bb")}
    derived.hands = {}

    derived.vpip(hand)

    for row in derived.handsplayers.values():
        assert (row["street0VPIChance"], row["street0VPI"], row["street0AggrChance"]) == (False, False, False)
    assert derived.hands["playersVpi"] == 0
