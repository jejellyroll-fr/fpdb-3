from decimal import Decimal

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules, fixed_limit_timeline


def test_call_is_legal_but_raise_is_not_when_only_opponent_is_all_in():
    state = FixedLimitRound(
        stacks={"Hero": Decimal("10"), "Villain": Decimal("0")},
        commitments={"Hero": Decimal("0"), "Villain": Decimal("1")},
        live_price=Decimal("1"),
        all_in={"Villain"},
        full_bets_used=1,
    )
    result = state.decision("Hero", FixedLimitRules(Decimal("1"), max_full_bets=4))
    assert result.can_call is True
    assert result.call_amount == Decimal("1")
    assert result.can_raise is False
    assert result.reason == "no_responsive_opponent"


def test_fixed_limit_cap_closes_raise_but_not_call_or_fold():
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("10")},
        commitments={"A": Decimal("2"), "B": Decimal("3")},
        live_price=Decimal("3"),
        full_bets_used=4,
    )
    result = state.decision("A", FixedLimitRules(Decimal("1"), max_full_bets=4))
    assert (result.can_check, result.can_call, result.can_fold, result.can_raise) == (False, True, True, False)
    assert result.reason == "fixed_limit_cap"


def test_fixed_limit_unknown_cap_preserves_non_raise_choices_and_marks_raise_unknown():
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("10")},
        commitments={"A": Decimal("0"), "B": Decimal("1")},
        live_price=Decimal("1"),
    )
    result = state.decision("A", FixedLimitRules(Decimal("1"), max_full_bets=None))
    assert result.can_call is True
    assert result.can_fold is True
    assert result.can_raise is None
    assert result.reason == "fixed_limit_rule_unknown"


def test_full_bet_reopens_prior_checker_until_fixed_limit_cap():
    rules = FixedLimitRules(Decimal("1"), max_full_bets=4)
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("10"), "C": Decimal("10")},
        commitments={"A": Decimal("0"), "B": Decimal("0"), "C": Decimal("0")},
    )
    state.apply("A", "check", rules=rules)
    state.apply("B", "bet", Decimal("1"), rules=rules)
    result = state.decision("A", rules)
    assert result.can_raise is True
    state.apply("A", "raise", Decimal("2"), total_to=Decimal("2"), rules=rules)
    assert state.full_bets_used == 2
    assert state.live_price == Decimal("2")


def test_short_all_in_call_is_not_a_raise_and_does_not_consume_cap():
    rules = FixedLimitRules(Decimal("1"), max_full_bets=4)
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("0.5")},
        commitments={"A": Decimal("0"), "B": Decimal("0")},
    )
    state.apply("A", "bet", Decimal("1"), total_to=Decimal("1"), rules=rules)
    before = state.full_bets_used
    state.apply("B", "calls", Decimal("0.5"), all_in=True, rules=rules)
    assert state.full_bets_used == before
    assert state.decision("A", rules).can_raise is False


def test_timeline_keeps_action_no_across_draw_events_and_marks_unknown_cap():
    timeline = fixed_limit_timeline(
        actions_by_street={
            "BLINDSANTES": [],
            "PREFLOP": [
                ("Hero", "discards", 1, None, False),
                ("Villain", "bets", Decimal("1"), False),
                ("Hero", "calls", Decimal("1"), False),
            ],
        },
        action_streets=("BLINDSANTES", "PREFLOP"),
        starting_stacks={"Hero": Decimal("10"), "Villain": Decimal("10")},
        bet_sizes_by_street={0: Decimal("1")},
        max_full_bets=None,
    )
    assert (0, 2) in timeline
    assert timeline[(0, 2)].can_check is True
    assert (0, 3) in timeline
    assert timeline[(0, 3)].can_call is True
    assert timeline[(0, 3)].can_raise is None


def test_stud_bringin_on_third_street_is_a_forced_live_post():
    timeline = fixed_limit_timeline(
        actions_by_street={
            "BLINDSANTES": [],
            "THIRD": [
                ("Bringin", "bringin", Decimal("0.5")),
                ("Hero", "calls", Decimal("0.5")),
                ("Villain", "calls", Decimal("0.5")),
            ],
        },
        action_streets=("BLINDSANTES", "THIRD"),
        starting_stacks={"Bringin": Decimal("10"), "Hero": Decimal("10"), "Villain": Decimal("10")},
        bet_sizes_by_street={0: Decimal("1")},
        max_full_bets=4,
    )
    assert (0, 1) not in timeline
    assert timeline[(0, 2)].to_call == Decimal("0.5")
    assert timeline[(0, 2)].can_call is True
    assert timeline[(0, 3)].to_call == Decimal("0.5")


def test_missing_bet_size_keeps_raise_rights_unknown_without_division_by_zero():
    timeline = fixed_limit_timeline(
        actions_by_street={"PREFLOP": [("A", "raises", Decimal("2"), None, False)]},
        action_streets=("BLINDSANTES", "PREFLOP"),
        starting_stacks={"A": Decimal("10"), "B": Decimal("10")},
        bet_sizes_by_street={},
        max_full_bets=4,
    )
    assert timeline[(0, 1)].can_raise is None
    assert timeline[(0, 1)].reason == "fixed_limit_rule_unknown"


def test_full_live_big_blind_consumes_one_fixed_limit_bet():
    timeline = fixed_limit_timeline(
        actions_by_street={
            "BLINDSANTES": [("BB", "big blind", Decimal("1"))],
            "PREFLOP": [("Hero", "calls", Decimal("1"))],
        },
        action_streets=("BLINDSANTES", "PREFLOP"),
        starting_stacks={"BB": Decimal("10"), "Hero": Decimal("10")},
        bet_sizes_by_street={-1: Decimal("1"), 0: Decimal("1")},
        max_full_bets=4,
    )
    assert timeline[(0, 2)].full_bets_used == 1


def test_short_all_in_does_not_reopen_after_check_and_cashout_is_not_decision():
    rules = FixedLimitRules(Decimal("1"), max_full_bets=4)
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("0.5"), "C": Decimal("10")},
        commitments={},
    )
    state.apply("A", "check", rules=rules)
    state.apply("B", "bets", Decimal("0.5"), all_in=True, rules=rules)
    decision = state.decision("A", rules)
    assert decision.can_raise is False
    assert decision.reason == "action_not_reopened"

    timeline = fixed_limit_timeline(
        actions_by_street={"PREFLOP": [("A", "cashout", Decimal("2")), ("B", "checks")]},
        action_streets=("BLINDSANTES", "PREFLOP"),
        starting_stacks={"A": Decimal("10"), "B": Decimal("10")},
        bet_sizes_by_street={0: Decimal("1")},
        max_full_bets=4,
    )
    assert (0, 1) not in timeline
    assert (0, 2) in timeline
