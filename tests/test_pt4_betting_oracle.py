"""Hand-calculated boundary cases for the independent betting oracle."""

from decimal import Decimal, localcontext

import pytest

from tools.pt4_betting_oracle import Action, reconstruct


def test_open_and_three_bet_with_blinds_and_dead_money() -> None:
    decisions = reconstruct(
        {"a": 100, "b": 100, "sb": 100, "bb": 100},
        [
            Action("sb", "blind", 5),
            Action("bb", "blind", 10),
            Action("a", "ante", 1),
            Action("a", "raise", 30),
            Action("b", "raise", 90),
        ],
        big_blind=10,
    )
    opening, reraise = decisions
    assert (opening.contribution, opening.remaining, opening.call_price) == (0, 99, 10)
    assert (opening.min_raise_to, opening.can_full_raise, opening.raise_level) == (20, True, 0)
    assert (reraise.current_bet, reraise.last_full_raise, reraise.min_raise_to) == (30, 20, 50)
    assert (reraise.bet_level, reraise.raise_level, reraise.can_raise) == (2, 1, True)


@pytest.mark.parametrize(
    ("stack", "full", "short", "reason"),
    [
        (30, False, False, "STACK_AT_OR_BELOW_CALL"),
        (31, False, True, "SHORT_ALL_IN_ONLY"),
        (49, False, True, "SHORT_ALL_IN_ONLY"),
        (50, True, False, "FULL_RAISE_AVAILABLE"),
    ],
)
def test_stack_at_call_and_minimum_raise_boundaries(stack, full, short, reason) -> None:
    decision = reconstruct(
        {"opener": 100, "actor": stack, "other": 100},
        [Action("opener", "raise", 30), Action("actor", "call")],
        big_blind=10,
    )[-1]
    assert decision.call_price == 30
    assert decision.min_raise_to == 50
    assert (decision.can_full_raise, decision.can_short_all_in, decision.reason) == (full, short, reason)
    assert decision.can_raise is (full or short)


def test_short_all_in_does_not_reopen_but_cumulative_shorts_do() -> None:
    stacks = {"a": 200, "b": 40, "c": 50, "d": 200}
    prefix = [Action("a", "raise", 30), Action("b", "raise", 40)]
    one = reconstruct(stacks, [*prefix, Action("a", "call")], big_blind=10)[-1]
    assert (one.call_price, one.reopened, one.can_raise, one.reason) == (10, False, False, "NOT_REOPENED")
    two = reconstruct(stacks, [*prefix, Action("c", "raise", 50), Action("a", "call")], big_blind=10)[-1]
    assert (two.call_price, two.last_full_raise, two.min_raise_to, two.reopened, two.can_full_raise) == (
        20,
        20,
        70,
        True,
        True,
    )


def test_reopening_is_specific_to_each_player() -> None:
    decisions = reconstruct(
        {"a": 200, "b": 40, "c": 50, "d": 200},
        [
            Action("a", "raise", 30),
            Action("b", "raise", 40),
            Action("d", "call"),
            Action("c", "raise", 50),
            Action("a", "call"),
            Action("d", "call"),
        ],
        big_blind=10,
    )
    assert decisions[-2].reopened  # 30 to 50 is a full increment.
    assert not decisions[-1].reopened  # 40 to 50 is only half an increment.


def test_no_responsive_opponent_even_with_chips_behind() -> None:
    decision = reconstruct(
        {"a": 100, "b": 10},
        [Action("b", "blind", 10), Action("a", "call")],
        big_blind=10,
    )[0]
    assert (decision.remaining, decision.call_price, decision.can_raise) == (100, 10, False)
    assert decision.reason == "NO_RESPONSIVE_OPPONENT"


def test_forced_live_and_dead_money_and_partial_call() -> None:
    decisions = reconstruct(
        {"a": "2.50", "b": "10.00", "c": "20.00"},
        [
            Action("a", "blind", "0.50"),
            Action("a", "dead", "0.25"),
            Action("b", "blind", "1.00"),
            Action("c", "raise", "3.00"),
            Action("a", "call"),
        ],
        big_blind="1.00",
    )
    d = decisions[-1]
    assert (d.contribution, d.remaining, d.call_price, d.payable_call) == (
        Decimal("0.50"),
        Decimal("1.75"),
        Decimal("2.50"),
        Decimal("1.75"),
    )
    assert not d.can_raise


def test_full_raise_after_short_raise_uses_last_full_increment() -> None:
    ds = reconstruct(
        {"a": 100, "b": 40, "c": 100},
        [Action("a", "raise", 30), Action("b", "raise", 40), Action("c", "raise", 60)],
        big_blind=10,
    )
    assert (ds[-1].last_full_raise, ds[-1].min_raise_to, ds[-1].can_full_raise) == (20, 60, True)


def test_fold_and_all_in_remove_responsive_players() -> None:
    ds = reconstruct(
        {"a": 100, "b": 100, "c": 10},
        [Action("c", "blind", 10), Action("b", "fold"), Action("a", "call")],
        big_blind=10,
    )
    assert ds[-1].reason == "NO_RESPONSIVE_OPPONENT"


@pytest.mark.parametrize("money", [1.5, True, "NaN", "Infinity", "-1", "invalid"])
def test_inexact_or_invalid_money_fails_closed(money) -> None:
    with pytest.raises(ValueError):
        reconstruct({"a": 100, "b": 100}, [], big_blind=money)


def test_money_is_exact_with_low_ambient_precision() -> None:
    with localcontext() as context:
        context.prec = 3
        decision = reconstruct(
            {"a": "1000.000001", "b": "1000.000001"},
            [Action("a", "raise", "3.000001"), Action("b", "call")],
            big_blind="1",
        )[-1]
    assert decision.call_price == Decimal("3.000001")
    assert decision.min_raise_to == Decimal("5.000002")


@pytest.mark.parametrize("money", ["1e18", "0.0000000000001"])
def test_unsupported_precision_fails_closed(money) -> None:
    with pytest.raises(ValueError, match="precision"):
        reconstruct({"a": 100, "b": 100}, [], big_blind=money)


@pytest.mark.parametrize("profile", ["NLHE_TOURNAMENT", "PLO", "FIXED_LIMIT", "UNKNOWN"])
def test_unsupported_rule_profiles_fail_closed(profile) -> None:
    with pytest.raises(ValueError, match="unsupported betting rule profile"):
        reconstruct({"a": 100, "b": 100}, [], big_blind=10, profile=profile)


@pytest.mark.parametrize(
    "actions",
    [
        [Action("a", "raise", 15)],  # Not an all-in.
        [Action("a", "raise", 101)],  # Beyond stack.
        [Action("a", "check")],  # Facing the big blind.
        [Action("a", "call", 11)],  # Call is a total, not a raise.
        [Action("a", "fold"), Action("a", "call")],
        [Action("a", "call"), Action("b", "blind", 5)],
        [Action("a", "blind", 20)],  # Straddles require a separate profile.
        [Action("a", "blind", 5), Action("a", "blind", 5)],
        [Action("missing", "fold")],
    ],
)
def test_inconsistent_actions_fail_closed(actions) -> None:
    with pytest.raises(ValueError):
        reconstruct({"a": 100, "b": 100}, actions, big_blind=10)


def test_decimal_exponent_limits_do_not_leak_into_oracle():
    with localcontext() as context:
        context.Emax = 2
        context.Emin = -2
        decision = reconstruct({"a": 1000, "b": 1000}, [Action("a", "fold")], big_blind=10)[0]
    assert decision.max_raise_to == 1000
    assert decision.can_full_raise


def test_fold_facing_three_bet_with_short_and_deep_stacks():
    actions = [Action("b", "blind", 1), Action("a", "raise", 3), Action("b", "raise", 8), Action("a", "fold")]
    short = reconstruct({"a": 8, "b": 100}, actions, big_blind=1)[-1]
    deep = reconstruct({"a": 30, "b": 100}, actions, big_blind=1)[-1]
    assert short.call_price == deep.call_price == 5
    assert not short.can_raise
    assert deep.can_full_raise
    assert short.remaining == short.payable_call
    assert deep.remaining > deep.payable_call
