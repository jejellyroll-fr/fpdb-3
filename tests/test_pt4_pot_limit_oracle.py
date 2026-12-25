"""Independent, hand-calculated boundaries for the preflop pot-limit profile."""

from decimal import Decimal, localcontext

import pytest

from tools.pt4_betting_oracle import Action, reconstruct

PROFILE = "PLO_CASH_POT_LIMIT_CUMULATIVE"


def test_pot_raise_uses_pot_after_call_and_live_contribution() -> None:
    decisions = reconstruct(
        {"sb": 100, "bb": 100, "a": 100, "b": 100},
        [
            Action("sb", "blind", 1),
            Action("bb", "blind", 2),
            Action("a", "raise", 7),
            Action("sb", "raise", 23),
            Action("b", "call"),
        ],
        big_blind=2,
        profile=PROFILE,
    )
    opening, reraise, caller = decisions
    assert (opening.pot_before, opening.call_price, opening.pot_after_call, opening.max_raise_to) == (3, 2, 5, 7)
    assert (reraise.pot_before, reraise.call_price, reraise.pot_after_call, reraise.max_raise_to) == (10, 6, 16, 23)
    assert (caller.pot_before, caller.call_price, caller.pot_after_call, caller.max_raise_to) == (32, 23, 55, 78)


def test_dead_money_and_stack_cap_are_exact() -> None:
    with localcontext() as ctx:
        ctx.prec = 3
        d = reconstruct(
            {"a": "0.60", "b": "10", "c": "10"},
            [
                Action("b", "blind", "0.20"),
                Action("c", "blind", "0.40"),
                Action("a", "dead", "0.01"),
                Action("a", "call"),
            ],
            big_blind="0.40",
            profile=PROFILE,
        )[0]
    assert (d.pot_before, d.pot_after_call, d.max_raise_to) == (
        Decimal("0.61"),
        Decimal("1.01"),
        Decimal("0.59"),
    )
    assert not d.can_full_raise and d.can_short_all_in


def test_above_pot_and_non_all_in_short_raise_rejected() -> None:
    stacks = {"a": 100, "b": 100, "c": 100}
    posts = [Action("b", "blind", 1), Action("c", "blind", 2)]
    for target in (3, 8, 100):
        with pytest.raises(ValueError):
            reconstruct(stacks, [*posts, Action("a", "raise", target)], big_blind=2, profile=PROFILE)


def test_short_all_in_does_not_reopen_but_cumulative_short_raises_do() -> None:
    stacks = {"a": 100, "b": 9, "c": 10, "d": 100}
    posts = [Action("d", "blind", 2), Action("c", "blind", 1)]
    first = reconstruct(
        stacks,
        [*posts, Action("a", "raise", 6), Action("b", "raise", 9), Action("a", "call")],
        big_blind=2,
        profile=PROFILE,
    )[-1]
    assert not first.reopened
    second = reconstruct(
        stacks,
        [*posts, Action("a", "raise", 6), Action("b", "raise", 9), Action("c", "raise", 10), Action("a", "call")],
        big_blind=2,
        profile=PROFILE,
    )[-1]
    assert second.reopened


def test_straddles_and_ambiguous_raise_amounts_fail_closed() -> None:
    with pytest.raises(ValueError):
        reconstruct({"a": 100, "b": 100}, [Action("a", "blind", 4)], big_blind=2, profile=PROFILE)
    with pytest.raises(ValueError):
        reconstruct(
            {"a": 100, "b": 100}, [Action("b", "blind", 2), Action("a", "raise_by", 4)], big_blind=2, profile=PROFILE
        )
    with pytest.raises(ValueError, match="explicit blind"):
        reconstruct({"a": 100, "b": 100}, [Action("a", "call")], big_blind=2, profile=PROFILE)


def test_return_requires_exact_uncalled_amount_after_action_finishes() -> None:
    stacks = {"a": 100, "b": 100, "c": 100}
    prefix = [Action("b", "blind", 1), Action("c", "blind", 2), Action("a", "raise", 7)]
    folds = [Action("b", "fold"), Action("c", "fold")]
    assert len(reconstruct(stacks, [*prefix, *folds, Action("a", "return", 5)], big_blind=2, profile=PROFILE)) == 3
    for suffix in (
        [Action("a", "return", 5)],
        [*folds, Action("a", "return", 4)],
        [*folds, Action("a", "return", 5), Action("c", "check")],
    ):
        with pytest.raises(ValueError):
            reconstruct(stacks, [*prefix, *suffix], big_blind=2, profile=PROFILE)


def test_folded_and_dead_money_remain_in_pot() -> None:
    d = reconstruct(
        {"a": 100, "b": 100, "c": 100, "d": 100},
        [
            Action("b", "blind", 1),
            Action("c", "blind", 2),
            Action("d", "ante", 1),
            Action("a", "raise", 8),
            Action("b", "fold"),
            Action("d", "call"),
        ],
        big_blind=2,
        profile=PROFILE,
    )[-1]
    assert (d.pot_before, d.call_price, d.pot_after_call, d.max_raise_to) == (12, 8, 20, 28)


def test_stack_at_pot_cap_is_a_real_all_in() -> None:
    posts = [Action("b", "blind", 1), Action("c", "blind", 2)]
    d = reconstruct({"a": 7, "b": 100, "c": 100}, [*posts, Action("a", "raise", 7)], big_blind=2, profile=PROFILE)[0]
    assert d.max_raise_to == 7 and d.can_full_raise
    boundary = reconstruct(
        {"a": 4, "b": 100, "c": 100}, [*posts, Action("a", "raise", 4)], big_blind=2, profile=PROFILE
    )[0]
    assert boundary.can_full_raise and not boundary.can_short_all_in
    with pytest.raises(ValueError, match="outside stack or current bet"):
        reconstruct({"a": 8, "b": 100, "c": 100}, [*posts, Action("a", "raise", 8)], big_blind=2, profile=PROFILE)


def test_short_call_uses_payable_amount_in_pot() -> None:
    d = reconstruct(
        {"a": 1, "b": 100, "c": 100},
        [Action("b", "blind", 1), Action("c", "blind", 2), Action("a", "call")],
        big_blind=2,
        profile=PROFILE,
    )[0]
    assert d.call_price == 2 and d.payable_call == 1 and d.pot_after_call == 4


@pytest.mark.parametrize("scale", [1, 10, 100])
def test_money_scaling_preserves_pot_limit_rights(scale: int) -> None:
    d = reconstruct(
        {"a": 100 * scale, "b": 100 * scale, "c": 100 * scale},
        [
            Action("b", "blind", scale),
            Action("c", "blind", 2 * scale),
            Action("a", "raise", 7 * scale),
            Action("b", "call"),
        ],
        big_blind=2 * scale,
        profile=PROFILE,
    )[-1]
    assert (d.pot_before, d.pot_after_call, d.max_raise_to) == (10 * scale, 16 * scale, 23 * scale)
    assert d.can_full_raise
