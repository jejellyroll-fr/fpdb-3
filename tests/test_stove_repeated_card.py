#!/usr/bin/env python3
"""A hand that repeats a card is stored without a showdown value, not refused.

poker-eval 1.3.6 reports bad input instead of answering it (poker-eval #618,
released with the typed features in #619): ``eval_hand`` refuses a holding that
names the same card twice, or a hole card that is also on the board. Histories
written that way exist, and three of the analytics golden fixtures are among
them, so before the guard the whole *file* failed to import and lost every hand
it held -- 74 stored instead of 84 in the fixtures' case.

The stove therefore checks the cards itself and stores the hand with no
evaluation when they repeat, which is what 1.3.3's silent nonsense used to
become. A holding it can read is evaluated as before: the control case below is
what keeps the guard from swallowing the ordinary path.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock

import pytest

import fpdb_3_legacy.DerivedStats as _derived_stats
from fpdb_3_legacy import Card
from fpdb_3_legacy.DerivedStats import DerivedStats

# assembleHandsStove is a no-op without the native engine, so the guard it grows
# for 1.3.6 cannot be exercised there.
pytestmark = pytest.mark.skipif(
    _derived_stats.pokereval is None,
    reason="requires the native poker-eval engine (pypoker-eval)",
)

# Row layout of handsstove as assembleHandsStove appends it.
_HL, _RANK_ID, _VALUE = 4, 5, 6

_FLOP = ["Ah", "7c", "2s"]

# Card.hands is keyed by name and carries the rank row its name belongs to.
_HAND_NAMES = {rank: name for name, (rank, _template) in Card.hands.items()}


def _hand(hole: list[str]):
    hand = MagicMock()
    hand.handid = "3100000003"
    hand.in_path = "-"
    hand.sitename = "Test"
    hand.gametype = {"category": "holdem", "type": "ring", "currency": "USD", "base": "hold"}
    hand.communityStreets = ["FLOP"]
    hand.board = {"PREFLOP": [], "FLOP": _FLOP, "TURN": [], "RIVER": []}
    hand.actions = {}
    hand.runItTimes = 0
    hand.players = [[1, "Boris", "100.00"]]
    hand.playerIds = {"Boris": 7}
    hand.dbid_hands = 42
    hand.pot.pots = [(Decimal("10.00"), ["Boris"])]
    hand.pot.common = {}
    hand.pot.stp = 0
    hand.collectees = {"Boris": Decimal("10.00")}
    hand.collected = [["Boris", "10.00"]]
    hand.rake = Decimal(0)
    hand.totalpot = Decimal("10.00")
    hand.cashedOut = False
    hand.adjustCollected = False
    hand.join_holecards = lambda _player, asList=False: hole  # noqa: ARG005, N803
    return hand


def _stats(hand):
    stats = DerivedStats()
    stats.handsplayers["Boris"] = {
        "sawShowdown": True,
        "showed": True,
        "street1Seen": True,
        "street2Seen": False,
        "street3Seen": False,
        "position": "B",
        "winnings": 0,
        "rake": 0,
    }
    stats.assembleHandsStove(hand)
    return stats


def _flop_rows(stats):
    return [row for row in stats.handsstove if row[2] == 1]


def test_a_hole_card_repeated_on_the_board_is_stored_without_a_value():
    """Boris holds the Ah, and the flop brings it again: not a hand to evaluate."""
    rows = _flop_rows(_stats(_hand(["Ah", "Kd"])))

    assert rows, "the hand is still stored, only without a showdown value"
    assert {row[_VALUE] for row in rows} == {0}
    assert {row[_RANK_ID] for row in rows} == {1}


def test_the_same_card_dealt_twice_to_one_player_is_stored_without_a_value():
    rows = _flop_rows(_stats(_hand(["Jh", "Jh"])))

    assert rows
    assert {row[_VALUE] for row in rows} == {0}


def test_a_holding_that_can_be_read_still_gets_its_value():
    """The control: the guard must not catch an ordinary holding."""
    rows = _flop_rows(_stats(_hand(["Kd", "Kc"])))

    assert rows
    assert {_HAND_NAMES[row[_RANK_ID]] for row in rows} == {"OnePair"}
    assert all(row[_VALUE] > 0 for row in rows)
    assert rows[0][_HL] == "h"


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-v"])
