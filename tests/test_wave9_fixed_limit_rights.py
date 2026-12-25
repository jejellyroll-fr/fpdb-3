"""Independent examples for synthetic, explicitly specified betting rules."""

from decimal import Decimal as D

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules, fixed_limit_timeline


def test_one_responder_with_all_in_player_is_not_automatically_heads_up():
    state = FixedLimitRound(
        {"A": D("10"), "B": D("10"), "C": D("0")},
        {"A": D("1"), "B": D("2"), "C": D("1.5")},
        live_price=D("2"),
        full_bets_used=2,
        all_in={"C"},
        last_action_price={"A": D("1")},
    )
    # This synthetic profile grants a heads-up exception but does not say
    # whether an all-in third player is ignored for its purposes.
    rules = FixedLimitRules(D("1"), 2, heads_up_uncapped=True)
    decision = state.decision("A", rules)
    assert decision.responders == ("B",)
    assert decision.can_raise is None
    assert decision.reason == "heads_up_cap_rule_unknown"
    state.folded.add("C")
    assert state.decision("A", rules).can_raise is True


@pytest.mark.parametrize("action", ["folds", "calls", "raises"])
def test_legal_rights_are_measured_before_the_observed_response(action):
    response = {
        "folds": ("A", "folds"),
        "calls": ("A", "calls", D("1"), False),
        "raises": ("A", "raises", D("2"), D("2"), D("1"), False),
    }[action]
    timeline = fixed_limit_timeline(
        {"BLINDSANTES": [], "PREFLOP": [("B", "bets", D("1"), D("1"), False), response]},
        ("BLINDSANTES", "PREFLOP"),
        {"A": D("10"), "B": D("10")},
        {0: D("1")},
        4,
    )
    before = timeline[(0, 2)]
    assert (before.can_fold, before.can_call, before.can_raise) == (True, True, True)
    assert before.to_call == D("1")


def test_unknown_cap_and_reopening_do_not_become_a_positive_raise_right():
    state = FixedLimitRound({"A": D("10"), "B": D("10")}, {})
    rules = FixedLimitRules(D("1"), None, heads_up_uncapped=None)
    assert state.decision("A", rules).can_bet is True
    state.apply("B", "bets", D("1"), total_to=D("1"), rules=rules)
    assert state.decision("A", rules).can_raise is None
    assert state.decision("A", rules).can_call is True


def test_short_all_ins_use_each_players_last_faced_price_under_explicit_test_rules():
    actions = [
        ("A", "bets", D("1"), D("1"), False),
        ("S1", "raises", D("1.4"), D("1.4"), True),
        ("C", "calls", D("1.4"), False),
        ("S2", "raises", D("2"), D("2"), True),
        ("A", "calls", D("1"), False),
        ("C", "calls", D("0.6"), False),
    ]
    timeline = fixed_limit_timeline(
        {"BLINDSANTES": [], "PREFLOP": actions},
        ("BLINDSANTES", "PREFLOP"),
        {"A": D("10"), "C": D("10"), "S1": D("1.4"), "S2": D("2")},
        {0: D("1")},
        4,
        rules_by_street={
            0: FixedLimitRules(D("1"), 4, D("0.75"), heads_up_uncapped=False, cumulative_short_all_ins=True)
        },
    )
    # A faces a cumulative increase of 1; C faces only 0.6 since calling.
    assert timeline[(0, 5)].can_raise is True
    assert timeline[(0, 6)].can_raise is False
    assert timeline[(0, 6)].reason == "action_not_reopened"


def test_short_all_in_with_unknown_threshold_keeps_raise_rights_unknown():
    state = FixedLimitRound({"A": D("10"), "B": D("0.5"), "C": D("10")}, {})
    rules = FixedLimitRules(D("1"), 4, all_in_full_bet_fraction=None, heads_up_uncapped=None)
    state.apply("A", "bets", D("1"), total_to=D("1"), rules=rules)
    # Give B a prior commitment to represent the remaining 0.5 chips.
    state.commitments["B"] = D("1")
    state.apply("B", "raises", D("0.5"), total_to=D("1.5"), all_in=True, rules=rules)
    decision = state.decision("A", rules)
    assert decision.can_call is True
    assert decision.can_raise is None
    assert decision.reason == "partial_all_in_rule_unknown"
