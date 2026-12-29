"""Forced-price decisions use the nominal blind even after a short post (#1458)."""

from decimal import Decimal as D

from fpdb_3_legacy.derived_stats_preflop import _positive_preflop_call_decisions
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_raise_eligibility import _parsed_stats


def test_short_big_blind_keeps_call_opportunity_without_raise_right():
    hand, stats = _parsed_stats("""PokerStars Game #990000001458: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Forced price' 3-max Seat #1 is the button
Seat 1: Button ($10 in chips)
Seat 2: Small ($10 in chips)
Seat 3: Big ($0.04 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.04 and is all-in
*** HOLE CARDS ***
Dealt to Button [4c 8h]
Button: folds
Small: calls $0.05
*** FLOP *** [2c 3d 7h]
*** TURN *** [2c 3d 7h] [Ts]
*** RIVER *** [2c 3d 7h Ts] [Kd]
Small collected $0.14 from pot
*** SUMMARY ***
Total pot $0.14 | Rake $0
Board [2c 3d 7h Ts Kd]
Seat 1: Button folded before Flop
Seat 2: Small collected ($0.14)
Seat 3: Big showed [Ac Ad] and lost
""")
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    small = timeline.decisions[("PREFLOP", 1)]
    assert (small.live_price, small.to_call, small.minimum_full_raise_to) == (D("0.10"), D("0.05"), D("0.20"))
    assert small.can_call and small.can_raise is False
    # The legacy helper sees only the actual short post; the supported timeline
    # supplies the nominal price for the production opportunity calculation.
    assert _positive_preflop_call_decisions(hand, hand.actions["PREFLOP"]) == [True, False]
    assert stats.handsplayers["Small"]["street0OpenLimpChance"] is True
    assert stats.handsplayers["Small"]["raiseFirstInChance"] is False
    assert stats.handsplayers["Small"]["street0OpenLimp"] is True
    assert stats.handsplayers["Big"]["street0VPIChance"] is False
