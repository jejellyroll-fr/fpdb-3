"""Independent pre-action no-limit boundaries for Wave 2."""

from decimal import Decimal as D

import pytest

from fpdb_3_legacy.raise_eligibility import BettingAction, PreActionBettingState


@pytest.mark.parametrize("short_to,reopened,increment", [(16, False, 10), (19, False, 10), (20, True, 10), (21, True, 11)])
def test_individual_reopening_after_short_or_full_raise(short_to, reopened, increment):
    state = PreActionBettingState(
        {"A": D(100), "B": D(100), "C": D(short_to), "D": D(100)}, minimum_raise=D(1)
    )
    state.apply(BettingAction("A", "bet", D(10)))
    state.apply(BettingAction("B", "call", D(10)))
    state.apply(BettingAction("C", "raise", D(short_to), total_to=D(short_to), all_in=True))
    # D has not acted. A has already faced and acted at 10.
    assert state.decision("D").can_raise
    state.apply(BettingAction("D", "call", D(short_to)))
    decision = state.decision("A")
    assert decision.to_call == D(short_to - 10)
    assert decision.can_call and decision.can_fold and not decision.can_check
    assert decision.can_raise is reopened
    assert decision.last_full_raise == D(increment)
    assert decision.minimum_full_raise_to == D(short_to + increment)


@pytest.mark.parametrize("stack,can_raise", [(5, False), (10, False), (11, True)])
def test_opponent_must_have_chips_beyond_existing_price_to_respond(stack, can_raise):
    state = PreActionBettingState({"A": D(10), "B": D(stack), "C": D(100)}, minimum_raise=D(1))
    state.apply(BettingAction("A", "bet", D(10), all_in=True))
    decision = state.decision("C")
    assert decision.can_call and decision.can_fold
    assert decision.can_raise is can_raise
    assert decision.responders == (("B",) if can_raise else ())
    if not can_raise:
        assert decision.reason == "no_responsive_opponent"
    # B can still call for less when its stack is below the wager.
    assert state.decision("B").can_call
    assert state.decision("B").can_raise is can_raise


def test_short_all_in_does_not_remove_other_live_side_pot_rights():
    state = PreActionBettingState(
        {"A": D(100), "B": D(100), "C": D(16), "D": D(100)}, minimum_raise=D(1)
    )
    state.apply(BettingAction("A", "bet", D(10)))
    state.apply(BettingAction("B", "call", D(10)))
    state.apply(BettingAction("C", "raise", D(16), total_to=D(16), all_in=True))
    decision = state.decision("D")
    assert decision.responders == ("A", "B")
    assert decision.can_raise
    state.apply(BettingAction("D", "call", D(16)))
    assert not state.decision("A").can_raise


def test_cumulative_short_all_ins_reopen_at_the_full_raise_threshold():
    state = PreActionBettingState(
        {"A": D(100), "B": D(16), "C": D(20), "D": D(100)}, minimum_raise=D(1)
    )
    state.apply(BettingAction("A", "bet", D(10)))
    state.apply(BettingAction("B", "raise", D(16), total_to=D(16), all_in=True))
    assert not state.decision("A").can_raise
    state.apply(BettingAction("C", "raise", D(20), total_to=D(20), all_in=True))
    assert state.decision("A").can_raise
    assert state.decision("D").can_raise
