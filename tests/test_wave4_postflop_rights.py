"""Synthetic multiway postflop legal rights and statistical attribution."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_raise_eligibility import _parsed_stats
from tests.test_wave2_postflop_raises import _hand


def _decision(hand, player, action, occurrence=0):
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    indices = [i for i, row in enumerate(hand.actions["FLOP"]) if row[0] == player and row[1] == action]
    return timeline.decisions[("FLOP", indices[occurrence])]


def test_short_raise_after_bet_and_cold_call_does_not_reopen_bettor():
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.30 to $0.70 and is all-in
Big: calls $0.70
Btn: calls $0.30
*** TURN *** [2s 7d 9c] [Jh]
Big: checks
Btn: checks
*** RIVER *** [2s 7d 9c Jh] [Qs]
Big: checks
Btn: checks
Btn collected $3.00 from pot"""
    hand, stats = _parsed_stats(_hand(small_stack="1.00", line=line, total="3.00", winner="Btn"))
    caller = _decision(hand, "Big", "calls")
    bettor = _decision(hand, "Btn", "calls")
    assert next(row for row in hand.actions["FLOP"] if row[:2] == ("Small", "raises"))[-1] is True
    assert caller.can_raise and caller.responders == ("Btn",)
    assert bettor.can_call and not bettor.can_raise
    assert str(bettor.to_call) == "0.30"
    assert stats.handsplayers["Small"]["street1CheckRaiseDoneV2"]
    assert not stats.handsplayers["Small"]["street1_3BChance"]
    assert not stats.handsplayers["Btn"]["street1_4BChance"]
    assert not stats.handsplayers["Btn"]["street1_4BDone"]


@pytest.mark.parametrize(
    "stack,can_raise,due", [("2.10", False, "0.80"), ("2.30", False, "0.80"), ("10", True, "0.80")]
)
def test_cold_caller_stack_caps_reentry_after_four_bet(stack, can_raise, due):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: calls $1.20
Btn: raises $0.80 to $2.00
Big: calls $0.80
Small: calls $0.80
*** TURN *** [2s 7d 9c] [Jh]
Small: checks
Btn: checks
*** RIVER *** [2s 7d 9c Jh] [Qs]
Small: checks
Btn: checks
Btn collected $6.90 from pot"""
    history = _hand(line=line, total="6.90", winner="Btn").replace("Seat 3: Big ($10", f"Seat 3: Big (${stack}")
    if stack == "2.10":
        history = history.replace("Big: calls $0.80", "Big: calls $0.60 and is all-in")
        history = history.replace("$6.90", "$6.70")
    elif stack == "2.30":
        history = history.replace("Big: calls $0.80", "Big: calls $0.80 and is all-in")
    hand, stats = _parsed_stats(history)
    caller = _decision(hand, "Big", "calls", 1)
    assert caller.to_call == Decimal(due)
    assert caller.remaining_stack == Decimal(stack) - Decimal("1.50")
    assert caller.can_call and caller.can_raise is can_raise
    assert caller.responders == ("Btn", "Small")
    bettor = _decision(hand, "Btn", "raises")
    assert bettor.can_raise and "Small" in bettor.responders
    assert stats.handsplayers["Btn"]["street1_3BChance"]
    assert stats.handsplayers["Btn"]["street1_3BDone"]
    assert stats.handsplayers["Small"]["street1_4BChance"]
    assert not stats.handsplayers["Small"]["street1_4BDone"]
    assert bool(stats.handsplayers["Big"]["street1_4BChance"]) is can_raise
    assert not stats.handsplayers["Big"]["street1_4BDone"]
