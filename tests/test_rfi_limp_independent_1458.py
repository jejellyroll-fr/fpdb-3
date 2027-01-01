"""Independent pre-action RFI and open-limp controls on synthetic hands."""

import pytest

from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_raise_eligibility import _parsed_stats


@pytest.mark.parametrize(("actions", "summary", "expected"), [
    ("Button: raises $0.20 to $0.30\nSmall: folds\nBig: folds\n"
     "Uncalled bet ($0.20) returned to Button\nButton collected $0.25 from pot",
     "Total pot $0.25 | Rake $0", {"Button": (True, True, True, False), "Small": (False, False, False, False)}),
    ("Button: calls $0.10\nSmall: folds\nBig: checks\n*** FLOP *** [2c 3d 7h]\n"
     "Big: bets $0.10\nButton: folds\nUncalled bet ($0.10) returned to Big\nBig collected $0.25 from pot",
     "Total pot $0.25 | Rake $0", {"Button": (True, True, False, True), "Small": (False, False, False, False),
                                      "Big": (False, False, False, False)}),
    ("Button: folds\nSmall: raises $0.20 to $0.30\nBig: folds\n"
     "Uncalled bet ($0.20) returned to Small\nSmall collected $0.20 from pot",
     "Total pot $0.20 | Rake $0", {"Button": (True, True, False, False), "Small": (True, True, True, False),
                                      "Big": (False, False, False, False)}),
])
def test_rfi_and_open_limp_are_distinct_from_the_action(actions, summary, expected):
    text = f"""PokerStars Hand #990000001459: Hold'em No Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 3-max Seat #1 is the button
Seat 1: Button ($10 in chips)
Seat 2: Small ($10 in chips)
Seat 3: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Button [As Kc]
{actions}
*** SUMMARY ***
{summary}
"""
    hand, stats = _parsed_stats(text)
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    for player, (rfi, limp, raised, called) in expected.items():
        row = stats.handsplayers[player]
        assert (bool(row["raiseFirstInChance"]), bool(row["street0OpenLimpChance"]),
                bool(row["raisedFirstIn"]), bool(row["street0OpenLimp"])) == (rfi, limp, raised, called)
    # Each first voluntary action has a positive nominal call price.
    first = timeline.decisions[("PREFLOP", 0)]
    assert first.pot_unopened and first.can_call and first.can_raise
