from decimal import Decimal

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import (
    FixedLimitRound,
    FixedLimitRules,
    _apply_forced_post,
    fixed_limit_timeline,
)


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


def test_opening_bet_requires_a_responder_and_known_bet_size():
    state = FixedLimitRound(
        stacks={"Hero": Decimal("10"), "Villain": Decimal("10")},
        commitments={},
    )
    assert state.decision("Hero", FixedLimitRules(Decimal("1"), 4)).can_bet is True
    assert state.decision("Hero", FixedLimitRules(Decimal("0"), 4)).can_bet is None
    assert state.decision("Hero", FixedLimitRules(Decimal("1"), None)).can_bet is True

    no_responder = FixedLimitRound(
        stacks={"Hero": Decimal("10"), "Villain": Decimal("0")},
        commitments={},
        all_in={"Villain"},
    )
    assert no_responder.decision("Hero", FixedLimitRules(Decimal("1"), 4)).can_bet is False


def test_bet_is_not_available_when_facing_a_price_or_after_cap():
    facing_price = FixedLimitRound(
        stacks={"Hero": Decimal("10"), "Villain": Decimal("10")},
        commitments={"Hero": Decimal("0"), "Villain": Decimal("1")},
        live_price=Decimal("1"),
    )
    assert facing_price.decision("Hero", FixedLimitRules(Decimal("1"), 4)).can_bet is False

    capped = FixedLimitRound(
        stacks={"Hero": Decimal("10"), "Villain": Decimal("10")},
        commitments={},
        full_bets_used=4,
    )
    assert capped.decision("Hero", FixedLimitRules(Decimal("1"), 4)).can_bet is False


def test_invalid_nonpositive_fixed_limit_cap_does_not_allow_an_opening_bet():
    round_state = FixedLimitRound(
        stacks={"Hero": Decimal("10"), "Villain": Decimal("10")},
        commitments={},
    )

    assert round_state.decision("Hero", FixedLimitRules(Decimal("1"), 0)).can_bet is None
    assert round_state.decision("Hero", FixedLimitRules(Decimal("1"), -1)).can_bet is None


def test_inactive_or_broke_actor_cannot_bet():
    inactive = FixedLimitRound(
        stacks={"Hero": Decimal("0"), "Villain": Decimal("10")},
        commitments={},
        all_in={"Hero"},
    )
    assert inactive.decision("Hero", FixedLimitRules(Decimal("1"), 4)).can_bet is False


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


def test_unknown_cap_does_not_hide_unopened_first_bet_with_a_live_responder():
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("10")}, commitments={}
    )
    result = state.decision("A", FixedLimitRules(Decimal("1"), max_full_bets=None))

    assert result.can_check is True
    assert result.can_bet is True
    assert result.can_raise is None
    assert result.responders == ("B",)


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


def test_missing_bet_size_keeps_timeline_unknown_without_division_by_zero():
    timeline = fixed_limit_timeline(
        {"BLINDSANTES": [], "PREFLOP": [("A", "bets", Decimal("1"), False)]},
        ("BLINDSANTES", "PREFLOP"),
        {"A": Decimal("10"), "B": Decimal("10")},
        {},
        4,
    )
    assert timeline[(0, 1)].can_raise is None
    assert timeline[(0, 1)].reason == "fixed_limit_rule_unknown"


def test_big_blind_counts_as_first_full_preflop_bet_toward_cap():
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [("BB", "big blind", Decimal("1"))],
            "PREFLOP": [
                ("A", "raises", Decimal("1"), Decimal("2"), Decimal("0"), False),
                ("BB", "raises", Decimal("1"), Decimal("3"), Decimal("0"), False),
                ("A", "raises", Decimal("1"), Decimal("4"), Decimal("0"), False),
                ("BB", "calls", Decimal("1"), False),
            ],
        },
        ("BLINDSANTES", "PREFLOP"),
        {"A": Decimal("20"), "BB": Decimal("20")},
        {0: Decimal("1")},
        4,
    )
    assert timeline[(0, 5)].full_bets_used == 4
    assert timeline[(0, 5)].can_raise is False


def test_stud_completion_consumes_call_and_raise_and_uses_cap():
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [],
            "THIRD": [
                ("Bringin", "bringin", Decimal("0.5")),
                ("Hero", "completes", Decimal("0.5"), Decimal("1"), Decimal("0.5"), False),
            ],
            "FOURTH": [
                ("Villain", "bets", Decimal("1"), Decimal("1"), False),
                ("Hero", "calls", Decimal("1"), False),
            ],
        },
        ("BLINDSANTES", "THIRD", "FOURTH"),
        {"Bringin": Decimal("10"), "Hero": Decimal("2"), "Villain": Decimal("10")},
        {0: Decimal("1"), 1: Decimal("1")},
        4,
    )
    assert timeline[(1, 4)].to_call == Decimal("1")
    assert timeline[(1, 4)].can_raise is False
    assert timeline[(1, 4)].reason == "stack_cannot_raise"


def test_stud_completion_of_partial_bringin_consumes_one_full_bet():
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [],
            "THIRD": [
                ("Bringin", "bringin", Decimal("0.10")),
                ("Hero", "completes", Decimal("0.15"), Decimal("0.25"), Decimal("0.10"), False),
                ("Villain", "checks", Decimal("0"), False),
            ],
        },
        ("BLINDSANTES", "THIRD"),
        {"Bringin": Decimal("10"), "Hero": Decimal("10"), "Villain": Decimal("10")},
        {0: Decimal("0.25")},
        1,
    )
    assert timeline[(0, 3)].full_bets_used == 1
    assert timeline[(0, 3)].can_raise is False
    assert timeline[(0, 3)].reason == "fixed_limit_cap"


def test_partial_all_in_threshold_is_explicit_or_cap_eligibility_is_unknown():
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("0.5")}, commitments={"A": 0, "B": 0}
    )
    state.apply(
        "B", "bets", Decimal("0.5"), total_to=Decimal("0.5"), all_in=True,
        rules=FixedLimitRules(Decimal("1"), 1, all_in_full_bet_fraction=Decimal("0.5")),
    )
    assert state.full_bets_used == 1
    assert state.decision("A", FixedLimitRules(Decimal("1"), 1)).can_raise is False

    unknown = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("0.25"), "C": Decimal("10")},
        commitments={"A": 0, "B": 0, "C": 0},
    )
    unknown.apply(
        "B", "bets", Decimal("0.25"), total_to=Decimal("0.25"), all_in=True,
        rules=FixedLimitRules(Decimal("1"), 1),
    )
    assert unknown.decision("A", FixedLimitRules(Decimal("1"), 1)).can_raise is None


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


def test_dead_and_both_blinds_keep_dead_money_out_of_live_commitments():
    state = FixedLimitRound(
        stacks={"Both": Decimal("10"), "SecondSB": Decimal("10")},
        commitments={},
    )
    rules = FixedLimitRules(Decimal("1"), max_full_bets=4)

    _apply_forced_post(state, ("Both", "both", Decimal("1.5")), "Both", "both", rules)
    _apply_forced_post(state, ("SecondSB", "secondsb", Decimal("0.5")), "SecondSB", "secondsb", rules)

    assert state.stacks == {"Both": Decimal("8.5"), "SecondSB": Decimal("9.5")}
    assert state.commitments == {"Both": Decimal("1"), "SecondSB": Decimal("0")}
    assert state.live_price == Decimal("1")
    assert state.full_bets_used == 1


def test_short_all_in_does_not_reopen_after_check_and_cashout_is_not_decision():
    rules = FixedLimitRules(Decimal("1"), max_full_bets=4)
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("0.5"), "C": Decimal("10")},
        commitments={},
    )
    state.apply("A", "check", rules=rules)
    state.apply("B", "bets", Decimal("0.5"), all_in=True, rules=rules)
    decision = state.decision("A", rules)
    assert decision.can_raise is None
    assert decision.reason == "partial_all_in_rule_unknown"

    timeline = fixed_limit_timeline(
        actions_by_street={"PREFLOP": [("A", "cashout", Decimal("2")), ("B", "checks")]},
        action_streets=("BLINDSANTES", "PREFLOP"),
        starting_stacks={"A": Decimal("10"), "B": Decimal("10")},
        bet_sizes_by_street={0: Decimal("1")},
        max_full_bets=4,
    )
    assert (0, 1) not in timeline
    assert (0, 2) in timeline


def test_aggregate_short_all_in_raises_reopen_after_one_full_bet_increment():
    rules = FixedLimitRules(
        Decimal("1"), max_full_bets=4, all_in_full_bet_fraction=Decimal("0.75"),
        cumulative_short_all_ins=True,
    )
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("0.5"), "C": Decimal("10"), "D": Decimal("0.5")},
        commitments={},
    )
    state.apply("A", "check", rules=rules)
    state.apply("B", "bets", Decimal("0.5"), total_to=Decimal("0.5"), all_in=True, rules=rules)
    state.apply("C", "calls", Decimal("0.5"), rules=rules)
    state.apply("D", "raises", Decimal("0.5"), total_to=Decimal("1"), all_in=True, rules=rules)

    decision = state.decision("A", rules)

    assert state.full_bets_used == 1
    assert decision.can_raise is True
    assert decision.reason == "raise_open"


def test_stud_completion_called_component_consumes_stack_and_cap():
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [],
            "THIRD": [
                ("Bringin", "bringin", Decimal("0.10")),
                # The .15 completion plus .10 called component spends the full .25 stack.
                ("Hero", "completes", Decimal("0.15"), Decimal("0.25"), Decimal("0.10"), False),
                ("Villain", "calls", Decimal("0.25"), False),
            ],
        },
        ("BLINDSANTES", "THIRD"),
        {"Bringin": Decimal("10"), "Hero": Decimal("0.25"), "Villain": Decimal("10")},
        {0: Decimal("0.25")},
        1,
    )

    response = timeline[(0, 3)]
    assert response.full_bets_used == 1
    assert response.can_raise is False
    assert "Hero" not in response.responders


@pytest.mark.parametrize("sizes", [{0: Decimal("1")}, {-1: Decimal("1"), 0: Decimal("1")}])
def test_combined_blind_uses_first_round_sizing_and_opens_one_level(sizes):
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [("BB", "big blind", Decimal("1")), ("Both", "both", Decimal("1.5"))],
            "PREFLOP": [
                ("Both", "checks"),
                ("A", "raises", Decimal("1"), Decimal("2"), Decimal("1"), False),
                ("BB", "raises", Decimal("1"), Decimal("3"), Decimal("1"), False),
                ("Both", "raises", Decimal("1"), Decimal("4"), Decimal("2"), False),
                ("A", "calls", Decimal("2"), False),
            ],
        },
        ("BLINDSANTES", "PREFLOP"),
        {"A": Decimal("20"), "BB": Decimal("20"), "Both": Decimal("20")},
        sizes,
        4,
    )
    assert timeline[(0, 3)].to_call == Decimal("0")
    assert timeline[(0, 3)].street_commitment == Decimal("1")
    assert timeline[(0, 3)].remaining_stack == Decimal("18.5")
    assert [timeline[(0, number)].full_bets_used for number in (3, 4, 5, 6, 7)] == [1, 1, 2, 3, 4]
    assert timeline[(0, 6)].can_raise is True
    assert timeline[(0, 7)].reason == "fixed_limit_cap"


def test_combined_blind_without_any_sizing_stays_unknown():
    timeline = fixed_limit_timeline(
        {"BLINDSANTES": [("Both", "both", Decimal("1.5"))], "PREFLOP": [("A", "folds")]},
        ("BLINDSANTES", "PREFLOP"),
        {"A": Decimal("20"), "Both": Decimal("20")},
        {},
        4,
    )
    assert timeline[(0, 2)].can_raise is None


def _short_all_in_over_bet(fraction):
    rules = FixedLimitRules(Decimal("1"), 4, all_in_full_bet_fraction=Decimal(fraction))
    state = FixedLimitRound(
        stacks={"A": Decimal("10"), "B": Decimal("1.5"), "C": Decimal("10"), "D": Decimal("2")},
        commitments={},
    )
    state.apply("A", "bets", Decimal("1"), total_to=Decimal("1"), rules=rules)
    state.apply("B", "raises", Decimal("1.5"), total_to=Decimal("1.5"), all_in=True, rules=rules)
    return state, rules


def test_partial_all_in_counted_as_full_bet_reopens_action():
    state, rules = _short_all_in_over_bet("0.5")

    assert state.full_bets_used == 2
    assert state.decision("A", rules).can_raise is True

    state.apply("A", "calls", Decimal("0.5"), rules=rules)
    assert state.decision("A", rules).reason == "action_not_reopened"


def test_cumulative_short_all_ins_reopen_only_players_facing_a_full_bet():
    state, rules = _short_all_in_over_bet("0.75")
    from dataclasses import replace

    rules = replace(rules, cumulative_short_all_ins=True)
    assert state.decision("A", rules).reason == "action_not_reopened"

    state.apply("C", "calls", Decimal("1.5"), rules=rules)
    state.apply("D", "raises", Decimal("2"), total_to=Decimal("2"), all_in=True, rules=rules)

    assert state.decision("A", rules).can_raise is True
    assert state.decision("C", rules).reason == "action_not_reopened"


@pytest.mark.parametrize("all_in", [False, True])
@pytest.mark.parametrize("kind", ["raises", "completes"])
def test_stud_completion_is_the_first_full_bet_and_reopens_callers(kind, all_in):
    bet = Decimal("0.04")
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [],
            "THIRD": [
                ("Bringin", "bringin", Decimal("0.02")),
                ("Limper", "calls", Decimal("0.02"), False),
                ("Hero", kind, Decimal("0.02"), bet, Decimal("0.02"), all_in),
                ("Bringin", "calls", Decimal("0.02"), False),
                ("Limper", "raises", bet, bet * 2, Decimal("0.02"), False),
                ("Bringin", "folds"),
            ],
        },
        ("BLINDSANTES", "THIRD"),
        {"Bringin": Decimal("10"), "Limper": Decimal("10"), "Hero": Decimal("10")},
        {0: bet},
        2,
    )
    assert timeline[(0, 4)].full_bets_used == 1
    assert timeline[(0, 5)].can_raise is True
    assert timeline[(0, 6)].full_bets_used == 2
    assert timeline[(0, 6)].reason == "fixed_limit_cap"


def test_raise_over_a_short_all_in_is_not_a_stud_completion():
    rules = FixedLimitRules(Decimal("1"), 4)
    state = FixedLimitRound(
        stacks={"A": Decimal("0.5"), "B": Decimal("10"), "C": Decimal("10")}, commitments={}
    )
    state.apply("A", "bets", Decimal("0.5"), total_to=Decimal("0.5"), all_in=True, rules=rules)
    state.apply("B", "raises", Decimal("1"), total_to=Decimal("1"), rules=rules)

    assert state.reopened == set()
    assert state.decision("C", rules).reason == "partial_all_in_rule_unknown"


def test_big_blind_option_is_a_raise_and_not_an_opening_bet():
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [("BB", "big blind", Decimal("1"))],
            "PREFLOP": [("A", "calls", Decimal("1"), False), ("BB", "checks")],
            "FLOP": [("BB", "checks")],
        },
        ("BLINDSANTES", "PREFLOP", "FLOP"),
        {"A": Decimal("20"), "BB": Decimal("20")},
        {0: Decimal("1"), 1: Decimal("1")},
        4,
    )
    option = timeline[(0, 3)]
    assert (option.can_check, option.can_bet, option.can_raise) == (True, False, True)
    # The next street starts unopened, so the same player may bet again.
    assert timeline[(1, 4)].can_bet is True


@pytest.mark.parametrize("kind", ["big blind", "both"])
def test_short_all_in_big_blind_keeps_the_nominal_opening_price(kind):
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [("SB", "small blind", Decimal("0.5")), ("BB", kind, Decimal("0.4"))],
            "PREFLOP": [
                ("A", "raises", Decimal("1"), Decimal("2"), Decimal("1"), False),
                ("SB", "calls", Decimal("1.5"), False),
            ],
        },
        ("BLINDSANTES", "PREFLOP"),
        {"A": Decimal("20"), "SB": Decimal("20"), "BB": Decimal("0.4")},
        {0: Decimal("1")},
        2,
    )
    opening = timeline[(0, 3)]
    assert (opening.to_call, opening.live_price, opening.full_bets_used) == (Decimal("1"), Decimal("1"), 1)
    assert opening.can_raise is True
    # The big blind and the raise are the two bets that the cap allows.
    assert timeline[(0, 4)].to_call == Decimal("1.5")
    assert timeline[(0, 4)].reason == "fixed_limit_cap"


def test_last_player_only_matches_the_chips_of_a_short_big_blind():
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [("SB", "small blind", Decimal("0.2")), ("BB", "big blind", Decimal("0.4"))],
            "PREFLOP": [("SB", "calls", Decimal("0.2"), False)],
        },
        ("BLINDSANTES", "PREFLOP"),
        {"SB": Decimal("20"), "BB": Decimal("0.4")},
        {0: Decimal("1")},
        4,
    )
    assert timeline[(0, 3)].to_call == Decimal("0.2")
    assert timeline[(0, 3)].reason == "no_responsive_opponent"


@pytest.mark.parametrize(
    ("heads_up_uncapped", "expected", "reason"),
    [
        (True, True, "heads_up_uncapped"),
        (False, False, "fixed_limit_cap"),
        (None, None, "heads_up_cap_rule_unknown"),
    ],
)
def test_timeline_propagates_heads_up_cap_policy(heads_up_uncapped, expected, reason):
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [],
            "PREFLOP": [
                ("Hero", "bets", Decimal("1"), Decimal("1"), False),
                ("Villain", "raises", Decimal("1"), Decimal("2"), Decimal("1"), False),
                ("Hero", "calls", Decimal("1"), False),
            ],
        },
        ("BLINDSANTES", "PREFLOP"),
        {"Hero": Decimal("10"), "Villain": Decimal("10")},
        {0: Decimal("1")},
        2,
        rules_by_street={
            0: FixedLimitRules(
                Decimal("1"), 2, heads_up_uncapped=heads_up_uncapped
            )
        },
    )

    assert timeline[(0, 3)].can_raise is expected
    assert timeline[(0, 3)].reason == reason


def test_heads_up_exception_is_applied_when_multiway_action_becomes_heads_up():
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [],
            "PREFLOP": [
                ("Hero", "bets", Decimal("1"), Decimal("1"), False),
                ("Villain", "raises", Decimal("1"), Decimal("2"), Decimal("1"), False),
                ("Third", "folds"),
                ("Hero", "calls", Decimal("1"), False),
            ],
        },
        ("BLINDSANTES", "PREFLOP"),
        {"Hero": Decimal("10"), "Villain": Decimal("10"), "Third": Decimal("10")},
        {0: Decimal("1")},
        2,
        rules_by_street={0: FixedLimitRules(Decimal("1"), 2, heads_up_uncapped=True)},
    )

    # Before Third folds the cap applies. Once only Hero and Villain remain,
    # the explicit profile exception permits a raise if action was reopened.
    assert timeline[(0, 3)].responders == ("Hero", "Villain")
    assert timeline[(0, 3)].can_raise is False
    assert timeline[(0, 4)].responders == ("Villain",)
    assert timeline[(0, 4)].can_raise is True
    assert timeline[(0, 4)].reason == "heads_up_uncapped"


@pytest.mark.parametrize(
    ("fraction", "expected"),
    [("0.49", True), ("0.50", True), ("0.51", False)],
)
def test_timeline_propagates_decimal_short_all_in_reopening_threshold(fraction, expected):
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [],
            "PREFLOP": [
                ("Hero", "bets", Decimal("1"), Decimal("1"), False),
                ("Short", "raises", Decimal("0.5"), Decimal("1.5"), Decimal("0.5"), True),
                ("Other", "calls", Decimal("1.5"), False),
                ("Hero", "calls", Decimal("0.5"), False),
            ],
        },
        ("BLINDSANTES", "PREFLOP"),
        {"Hero": Decimal("10"), "Short": Decimal("1"), "Other": Decimal("10")},
        {0: Decimal("1")},
        4,
        rules_by_street={
            0: FixedLimitRules(
                Decimal("1"), 4, all_in_full_bet_fraction=Decimal(fraction), heads_up_uncapped=False
            )
        },
    )

    assert timeline[(0, 4)].can_raise is expected
    assert timeline[(0, 4)].reason == ("raise_open" if expected else "action_not_reopened")


def test_timeline_accumulates_multiple_short_all_ins_using_full_bet_threshold():
    timeline = fixed_limit_timeline(
        {
            "BLINDSANTES": [],
            "PREFLOP": [
                ("Hero", "bets", Decimal("1"), Decimal("1"), False),
                ("Short1", "raises", Decimal("0.3"), Decimal("1.3"), Decimal("0.3"), True),
                ("Short2", "raises", Decimal("0.4"), Decimal("1.7"), Decimal("0.4"), True),
                ("Short3", "raises", Decimal("0.3"), Decimal("2"), Decimal("0.3"), True),
                ("Other", "calls", Decimal("2"), False),
                ("Hero", "calls", Decimal("1"), False),
            ],
        },
        ("BLINDSANTES", "PREFLOP"),
        {
            "Hero": Decimal("10"),
            "Short1": Decimal("1.3"),
            "Short2": Decimal("1.7"),
            "Short3": Decimal("2"),
            "Other": Decimal("10"),
        },
        {0: Decimal("1")},
        4,
        rules_by_street={
            0: FixedLimitRules(
                Decimal("1"), 4, all_in_full_bet_fraction=Decimal("0.75"), heads_up_uncapped=False,
                cumulative_short_all_ins=True,
            )
        },
    )

    assert timeline[(0, 6)].can_raise is True
    assert timeline[(0, 6)].reason == "raise_open"
