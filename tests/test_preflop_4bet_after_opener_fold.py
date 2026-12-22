"""Preflop 4-bet actions remain visible after the original opener folds (#1451)."""

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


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

    def get_site_id(self, _site_name):
        return 32


@pytest.mark.parametrize(
    ("later_actions", "expected_c4b_done", "expected_fold_to_4b", "summary"),
    [
        (
            "Btn: raises $1.40 to $2.40\nSmall: folds\nUncalled bet ($1.40) returned to Btn\nBtn collected $2.40 from pot",
            True,
            True,
            "Total pot $2.40 | Rake $0\nSeat 1: Co folded before Flop\nSeat 2: Btn collected ($2.40)\n"
            "Seat 3: Small folded before Flop\nSeat 4: Big folded before Flop",
        ),
        (
            "Btn: folds\nSmall collected $1.75 from pot",
            False,
            False,
            "Total pot $1.75 | Rake $0\nSeat 1: Co folded before Flop\nSeat 2: Btn folded before Flop\n"
            "Seat 3: Small collected ($1.75)\nSeat 4: Big folded before Flop",
        ),
    ],
    ids=["caller-4bets-then-squeezer-folds", "caller-folds-after-opener"],
)
def test_squeeze_actions_continue_after_opener_folds(
    later_actions, expected_c4b_done, expected_fold_to_4b, summary
):
    parser = PokerStars(config=_Config())
    parser.obs = f"""PokerStars Game #99000000013: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: raises $0.20 to $0.30
Btn: calls $0.30
Small: raises $0.90 to $1
Big: folds
Co: folds
{later_actions}
*** SUMMARY ***
{summary}
"""
    parser.index = 0
    parser.readFile = lambda: True
    raw_hands = parser.allHandsAsList()
    assert len(raw_hands) == 1
    hand = parser.processHand(raw_hands[0])

    stats = DerivedStats()
    stats.getStats(hand)

    assert stats.handsplayers["Co"]["street0_FoldTo3BChance"] is True
    assert stats.handsplayers["Co"]["street0_FoldTo3BDone"] is True
    assert stats.handsplayers["Btn"]["street0_C4BChance"] is True
    assert stats.handsplayers["Btn"].get("street0_C4BDone", False) is expected_c4b_done
    assert stats.handsplayers["Small"].get("street0_FoldTo4BChance", False) is expected_fold_to_4b
    assert stats.handsplayers["Small"].get("street0_FoldTo4BDone", False) is expected_fold_to_4b
