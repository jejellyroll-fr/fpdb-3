"""Synthetic, explicitly selected pot-limit policy; no room policy is inferred."""

from decimal import Decimal as D

import pytest

from fpdb_3_legacy.raise_eligibility import BettingAction, PotLimitPolicy, PreActionBettingState


def _state(stack=100, pot_limit=True):
    policy = PotLimitPolicy("synthetic-pot-limit", "1", "synthetic fixture") if pot_limit else None
    state = PreActionBettingState(
        {"A": D(100), "B": D(100), "C": D(stack)},
        minimum_raise=D(5),
        pot_limit_policy=policy,
        betting_variant="PLO4" if pot_limit else "NLHE",
    )
    state.apply(BettingAction("A", "post", D(10), live_post=False))
    state.next_street()
    state.apply(BettingAction("A", "bet", D(5)))
    return state


def test_pot_limit_bounds_use_pre_action_pot_and_call_price():
    decision = _state().decision("C")
    assert decision.pot_before == D(15)
    assert decision.to_call == D(5)
    assert decision.minimum_full_raise_to == D(10)
    assert decision.maximum_raise_to == D(25)
    assert decision.rule_provenance == "synthetic-pot-limit:1 (synthetic fixture)"
    assert decision.permits_raise_to(D(10))
    assert decision.permits_raise_to(D(25))
    assert not decision.permits_raise_to(D(26))
    assert _state(pot_limit=False).decision("C").permits_raise_to(D(26))


@pytest.mark.parametrize(("stack", "can_raise", "maximum"), [(5, False, 5), (8, True, 8)])
def test_call_only_and_short_all_in_are_distinct(stack, can_raise, maximum):
    decision = _state(stack).decision("C")
    assert decision.can_call
    assert decision.can_raise is can_raise
    assert decision.maximum_raise_to == D(maximum)
    assert decision.permits_raise_to(D(maximum)) is can_raise
    assert not decision.permits_raise_to(D(10))


def test_no_responder_cannot_raise_even_with_pot_limit_room():
    state = _state()
    state.apply(BettingAction("A", "fold"))
    state.apply(BettingAction("B", "fold"))
    assert not state.decision("C").can_raise


def test_pot_limit_policy_requires_provenance_and_matching_variant():
    with pytest.raises(ValueError, match="source"):
        PotLimitPolicy("test", "1", "")
    with pytest.raises(ValueError, match="restricted"):
        PotLimitPolicy("test", "1", "fixture", variant="NLHE")
    policy = PotLimitPolicy("test", "1", "fixture")
    with pytest.raises(ValueError, match="variant"):
        PreActionBettingState({"A": D(10)}, pot_limit_policy=policy, betting_variant="NLHE")


def test_non_nl_variants_cannot_silently_use_no_limit_sizing():
    with pytest.raises(ValueError, match="explicit pot-limit policy"):
        PreActionBettingState({"A": D(10)}, betting_variant="PLO4")
    with pytest.raises(ValueError, match="Unsupported"):
        PreActionBettingState({"A": D(10)}, betting_variant="FL")
