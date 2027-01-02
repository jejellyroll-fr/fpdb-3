"""Independent boundary checks for the explicit NLHE and PLO4 policies."""

from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.decision_identity import SourceDecisionId
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.raise_eligibility import (
    BettingAction,
    PotLimitPolicy,
    PreActionBettingState,
    hand_decision_timeline,
)


def _state(variant, stacks):
    policy = PotLimitPolicy("synthetic-standard-pot", "1", "explicit test rules") if variant == "PLO4" else None
    return PreActionBettingState(
        {name: D(stack) for name, stack in stacks.items()},
        minimum_raise=D(1),
        betting_variant=variant,
        pot_limit_policy=policy,
        reopening_policy="cumulative_full_increment",
    )


@pytest.mark.parametrize("variant", ["NLHE", "PLO4"])
@pytest.mark.parametrize("shove,reopened", [(19, False), (20, True), (21, True)])
def test_full_increment_boundary_is_actor_specific(variant, shove, reopened):
    state = _state(variant, {"A": 100, "B": 100, "C": shove, "D": 100})
    state.apply(BettingAction("A", "bet", D(10)))
    state.apply(BettingAction("B", "call", D(10)))
    state.apply(BettingAction("C", "raise", D(shove), total_to=D(shove), all_in=True))
    fresh = state.decision("D")
    assert fresh.can_raise is True
    assert fresh.minimum_full_raise_to == D(shove + max(10, shove - 10))
    assert fresh.permits_raise_to(D(shove + max(10, shove - 10))) is True
    state.apply(BettingAction("D", "call", D(shove)))
    prior = state.decision("A")
    assert prior.to_call == D(shove - 10)
    assert prior.action_reopened is reopened
    assert prior.can_raise is reopened
    assert state.decision("B").can_raise is reopened
    if reopened:
        assert prior.minimum_full_raise_to == D(shove + max(10, shove - 10))
        assert prior.permits_raise_to(D(shove + max(10, shove - 10))) is True


@pytest.mark.parametrize("variant", ["NLHE", "PLO4"])
def test_short_shove_leaves_fresh_and_prior_actors_different_rights(variant):
    state = _state(variant, {"A": 100, "B": 100, "C": 16, "D": 100})
    state.apply(BettingAction("A", "bet", D(10)))
    state.apply(BettingAction("B", "call", D(10)))
    state.apply(BettingAction("C", "raise", D(16), total_to=D(16), all_in=True))
    fresh = state.decision("D")
    assert fresh.reason == "raise_open"
    assert fresh.minimum_full_raise_to == D(26)
    assert fresh.permits_raise_to(D(26)) is True
    state.apply(BettingAction("D", "call", D(16)))
    prior = state.decision("A")
    assert (prior.to_call, prior.can_raise, prior.reason) == (D(6), False, "action_not_reopened")


@pytest.mark.parametrize("variant", ["NLHE", "PLO4"])
def test_no_responder_and_deep_responder(variant):
    state = _state(variant, {"SB": 100, "BB": 16, "BTN": 100})
    state.apply(BettingAction("SB", "bet", D(10)))
    state.apply(BettingAction("BB", "raise", D(16), total_to=D(16), all_in=True))
    assert state.decision("BTN").reason == "raise_open"
    assert state.decision("SB").reason == "action_not_reopened"
    state.apply(BettingAction("BTN", "fold"))
    assert state.decision("SB").reason == "no_responsive_opponent"
    assert state.decision("SB").can_raise is False
    assert "side_pot_eligibility" in state.decision("SB").unsupported_rules


@pytest.mark.parametrize("variant", ["NLHE", "PLO4"])
@pytest.mark.parametrize("stack", [5, 8, 100])
def test_pot_boundary_with_call_only_and_short_all_in(variant, stack):
    state = _state(variant, {"A": 100, "B": stack, "C": 100})
    state.apply(BettingAction("A", "post", D(10), live_post=False))
    state.next_street()
    state.apply(BettingAction("A", "bet", D(5)))
    decision = state.decision("B")
    assert decision.pot_before == D(15)
    assert decision.to_call == D(5)
    assert decision.minimum_full_raise_to == D(10)
    assert decision.can_call is True
    assert decision.can_call_all_in is (stack == 5)
    assert decision.can_short_all_in_raise is (stack == 8)
    assert decision.can_full_raise is (stack == 100)
    assert decision.can_raise is (stack > 5)
    if stack == 100:
        assert decision.permits_raise_to(D(25)) is True
        assert decision.permits_raise_to(D(26)) is (variant == "NLHE")


def test_missing_raise_bounds_remain_unknown():
    state = _state("NLHE", {"A": 100, "B": 100})
    state.apply(BettingAction("A", "bet", D(10)))
    decision = replace(state.decision("B"), minimum_full_raise_to=None)
    assert decision.can_raise is True
    assert decision.can_full_raise is None
    assert decision.can_short_all_in_raise is None
    assert decision.permits_raise_to(D(20)) is None
    assert decision.permits_raise_to(D(10)) is False
    denied = replace(decision, actions=replace(decision.actions, can_raise=False))
    assert denied.can_full_raise is False
    assert denied.can_short_all_in_raise is False
    assert denied.permits_raise_to(D(20)) is False


def _hand(outcome, later):
    return SimpleNamespace(
        sitename="Synthetic", handid="99000001448",
        gametype={"base": "hold", "category": "holdem", "limitType": "nl", "bb": "1"},
        players=[(1, "A", "100"), (2, "B", "100"), (3, "C", "100")],
        _source_seats=((1, "A", "100", False), (2, "B", "100", False), (3, "C", "100", False)),
        sitout=set(), dealt=set(), collectees=set(), shown=set(),
        actionStreets=["BLINDSANTES", "PREFLOP", "FLOP"],
        actions={
            "BLINDSANTES": [("A", "small blind", D("0.5")), ("B", "big blind", D(1))],
            "PREFLOP": [("C", "raises", D(2), D(3), D(1), False), ("A", "folds"), ("B", "calls", D(2), False)],
            "FLOP": [("B", "checks"), ("C", "bets", D(4), False), outcome, *later],
        },
    )


@pytest.mark.parametrize("category", ["6_holdem", "aof_holdem", "2_holdem", "fusion", "shortdeck", "omahahilo"])
def test_unknown_no_limit_variants_do_not_inherit_nlhe_rights(category):
    hand = _hand(("B", "calls", D(4), False), [])
    assert hand_decision_timeline(hand).unsupported_reason is None
    hand.gametype["category"] = category
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is None
    assert timeline.unsupported_reason == "unsupported_betting_structure"


def test_current_outcome_and_future_do_not_change_pre_action_rights():
    outcomes = [
        (("B", "folds"), []),
        (("B", "calls", D(4), False), []),
        (("B", "raises", D(8), D(12), D(4), False), [("C", "calls", D(8), False)]),
        (("B", "raises", D(8), D(12), D(4), False), [("C", "folds")]),
    ]
    snapshots = []
    for outcome, later in outcomes:
        timeline = hand_decision_timeline(_hand(outcome, later))
        assert timeline.decisions is not None
        snapshots.append(timeline.decisions["FLOP", 2])
    assert all(snapshot == snapshots[0] for snapshot in snapshots)
    assert snapshots[0].can_raise is True
    source = snapshots[0].source_id
    assert source == SourceDecisionId("Synthetic", "99000001448", "NLHE", 2, "flop", 8)
    for statistic in ("three_bet", "four_bet", "squeeze", "check_raise"):
        identity = source.for_statistic(statistic, "2")
        assert (identity.room, identity.hand, identity.variant, identity.seat, identity.street,
                identity.source_action, identity.statistic) == (
                    "Synthetic", "99000001448", "NLHE", 2, "flop", 8, statistic
                )


def test_fixed_limit_cannot_leak_into_no_limit_or_pot_limit_state():
    fixed = FixedLimitRound(stacks={"A": D(100), "B": D(100)}, commitments={}, full_bets_used=4)
    assert fixed.decision("A", FixedLimitRules(D(10), 4)).can_bet is False
    for variant in ("NLHE", "PLO4"):
        state = _state(variant, {"A": 100, "B": 100})
        state.apply(BettingAction("A", "bet", D(5)))
        assert state.decision("B").permits_raise_to(D(11)) is True
    assert fixed.decision("A", FixedLimitRules(D(10), 4)).can_bet is False
    with pytest.raises(ValueError, match="Unsupported betting variant"):
        _state("FL", {"A": 100, "B": 100})


def test_context_preserves_actor_specific_pot_limit_bounds():
    state = _state("PLO4", {"A": 100, "B": 100, "C": 100})
    state.apply(BettingAction("A", "post", D(10)))
    state.next_street()
    state.apply(BettingAction("A", "bet", D(5)))
    legal = state.decision("B")
    hand = SimpleNamespace(
        handid=1448, sitename="Synthetic", hero="B", maxseats=3, board={},
        gametype={"base": "hold", "category": "omahahi", "limitType": "pl"},
        actionStreets=["BLINDSANTES", "PREFLOP", "FLOP"],
    )
    rows = [
        {"actionNo": 1, "street": 1, "player": "A", "actionType": "bets"},
        {"actionNo": 2, "street": 1, "player": "B", "actionType": "calls", "toCall": 500},
    ]
    contexts = decision_contexts(hand, {"A": {}, "B": {}, "C": {}}, rows, {("B", 2): legal})
    context = next(row for row in contexts if row.player_id == "B")
    assert (context.minimum_full_raise_to, context.maximum_raise_to) == (D(10), D(25))
    assert context.action_reopened is True
    assert context.reopening_policy == "cumulative_full_increment"
    assert context.rule_version == legal.rule_version
    assert context.rule_provenance == legal.rule_provenance
    unknown = next(row for row in decision_contexts(hand, {"A": {}, "B": {}, "C": {}}, rows)
                   if row.player_id == "B")
    assert unknown.minimum_full_raise_to is None
    assert unknown.maximum_raise_to is None
    assert unknown.action_reopened is None
