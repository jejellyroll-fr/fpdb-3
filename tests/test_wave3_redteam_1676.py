"""Independent source-boundary regression checks."""
from decimal import Decimal as D

from fpdb_3_legacy.raise_eligibility import _forced_post_actions


def test_dead_post_is_not_a_live_blind():
    (post,) = _forced_post_actions(("A", "dead blind", D("0.20"), False), {"A"})
    assert post.amount_added == D("0.20")
    assert post.live_post is False


def test_straddle_source_is_a_live_post():
    (post,) = _forced_post_actions(("A", "straddle", D("0.20"), False), {"A"})
    assert post.amount_added == D("0.20")
    assert post.live_post is True


def test_all_in_actor_cannot_raise_again():
    from fpdb_3_legacy.raise_eligibility import BettingAction, PreActionBettingState

    state = PreActionBettingState({"A": D(100), "B": D(100), "C": D(100)}, minimum_raise=D(1))
    state.apply(BettingAction("A", "bet", D(10), all_in=True))
    state.apply(BettingAction("B", "raise", D(20), total_to=D(20)))
    assert state.decision("A").can_raise is False


def test_exact_call_stack_cannot_raise_in_no_limit():
    from fpdb_3_legacy.raise_eligibility import BettingAction, PreActionBettingState

    state = PreActionBettingState({"A": D(100), "B": D(100), "C": D(10)}, minimum_raise=D(1))
    state.apply(BettingAction("A", "bet", D(10)))
    decision = state.decision("C")
    assert decision.can_call_all_in is True
    assert decision.can_raise is False
