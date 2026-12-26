"""Independent pre-action four-bet expectations on synthetic PokerStars hands."""

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline


class _Config:
    def get_import_parameters(self):
        return {
            "saveActions": True,
            "callFpdbHud": False,
            "cacheSessions": False,
            "publicDB": False,
            "importFilters": [],
            "handCount": 0,
            "fastFold": False,
            "ringFilter": True,
            "tourneyFilter": True,
        }

    def get_site_id(self, _sitename):
        return 32


def _parse(text):
    parser = PokerStars(config=_Config())
    parser.obs = text
    parser.index = 0
    parser.readFile = lambda: True
    hands = parser.allHandsAsList()
    assert len(hands) == 1
    hand = parser.processHand(hands[0])
    stats = DerivedStats()
    stats.getStats(hand)
    return hand, stats.handsplayers


def _facing_three_bet(stack, action="folds"):
    all_in = " and is all-in" if stack == "1" else ""
    tail = (
        "Uncalled bet ($0.70) returned to Big\nBig collected $0.65 from pot"
        if action == "folds"
        else "Big: folds\nUncalled bet ($0.70) returned to Btn\nBtn collected $2.05 from pot"
    )
    big_summary = "collected ($0.65)" if action == "folds" else "folded before Flop"
    btn_summary = "folded before Flop" if action == "folds" else "collected ($2.05)"
    return f"""PokerStars Game #99000000005: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Wave 2' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big (${stack} in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: folds
Big: raises $0.70 to $1{all_in}
Btn: {action}
{tail}
*** SUMMARY ***
Total pot {"$0.65" if action == "folds" else "$2.05"} | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn {btn_summary}
Seat 3: Small folded before Flop
Seat 4: Big {big_summary}
"""


@pytest.mark.parametrize(("stack", "expected"), [("1", False), ("10", True)])
def test_opener_facing_same_three_bet_with_or_without_responder(stack, expected):
    hand, players = _parse(_facing_three_bet(stack))
    assert players["Btn"]["street0_2BDone"] is True
    assert players["Btn"]["street0_FoldTo3BChance"] is True
    assert players["Btn"]["street0_FoldTo3BDone"] is True
    assert players["Btn"]["street0_4BChance"] is expected
    assert players["Btn"].get("street0_4BDone", False) is False
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    actions = hand.actions[hand.actionStreets[1]]
    index = next(i for i, action in enumerate(actions) if action[:2] == ("Btn", "folds"))
    assert timeline.decisions[(hand.actionStreets[1], index)].can_raise is expected


def test_legal_four_bet_is_recorded_separately_from_earlier_open():
    hand, players = _parse(_facing_three_bet("10", "raises $0.70 to $1.70"))
    assert hand.handid == "99000000005"
    assert players["Btn"]["street0_2BDone"] is True
    assert players["Btn"]["street0_4BChance"] is True
    assert players["Btn"]["street0_4BDone"] is True
    assert players["Btn"]["street0_FoldTo3BChance"] is True
    assert players["Btn"].get("street0_FoldTo3BDone", False) is False


@pytest.mark.parametrize(("stack", "cold_chance"), [("1", False), ("10", True)])
def test_opener_and_cold_four_bet_are_separate_decisions(stack, cold_chance):
    all_in = " and is all-in" if stack == "1" else ""
    text = f"""PokerStars Game #99000000015: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Wave 2' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small (${stack} in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Co [4c 8h]
Co: raises $0.20 to $0.30
Btn: calls $0.30
Small: raises $0.70 to $1{all_in}
Big: folds
Co: folds
Btn: folds
Uncalled bet ($0.70) returned to Small
Small collected $1 from pot
*** SUMMARY ***
Total pot $1 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small collected ($1)
Seat 4: Big folded before Flop
"""
    _, players = _parse(text)
    # Btn remains able to respond when Co decides, even if Small is all-in.
    assert players["Co"]["street0_4BChance"] is True
    assert players["Co"]["street0_FoldTo3BDone"] is True
    assert players["Co"].get("street0_4BDone", False) is False
    # Co has folded by the time Btn decides. Only Small can now respond.
    assert players["Btn"]["street0_C4BChance"] is cold_chance
    assert players["Btn"].get("street0_C4BDone", False) is False


@pytest.mark.parametrize(
    ("price", "increment", "reopened"), [("0.40", "0.10", False), ("0.50", "0.20", True), ("0.60", "0.30", True)]
)
def test_short_and_full_three_bet_reopening_with_a_live_side_pot(price, increment, reopened):
    text = f"""PokerStars Game #99000000007: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Wave 2' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big (${price} in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: calls $0.25
Big: raises ${increment} to ${price} and is all-in
Btn: folds
Small: folds
Uncalled bet (${increment}) returned to Big
Big collected $0.90 from pot
*** SUMMARY ***
Total pot $0.90 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected ($0.90)
"""
    _, players = _parse(text)
    # Small can contest a raise. Btn's individual reopening right depends on
    # the increment faced since opening, irrespective of the selected fold.
    assert players["Btn"]["street0_4BChance"] is reopened
    assert players["Btn"]["street0_FoldTo3BDone"] is True
    assert players["Btn"].get("street0_4BDone", False) is False
    # Co folded before the opening raise. Small has called the open and
    # later faces the all-in alone after Btn folds, so no one can respond.
    assert players["Co"]["street0_4BChance"] is False
    assert players["Co"]["street0_C4BChance"] is False
    assert players["Small"]["street0_4BChance"] is False
    assert players["Small"]["street0_C4BChance"] is False
