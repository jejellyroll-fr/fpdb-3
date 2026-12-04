"""Bets and pots as exact chip stacks (#948), Qt-free.

After thecrawler1's fork (thecrawler1/fpdb-3, ``test/test_replayer_chips.py``).
"""

from __future__ import annotations

from decimal import Decimal, localcontext

import pytest

from fpdb_3_legacy.replayer_chips import (
    CASH_QUANTUM,
    TOURNAMENT_QUANTUM,
    ChipStack,
    chip_stacks,
    composition_text,
    denomination_text,
    replay_quantum,
)


def _total(stacks: list[ChipStack]) -> Decimal:
    return sum((stack.value for stack in stacks), Decimal(0))


@pytest.mark.parametrize(
    ("amount", "quantum"),
    [
        (Decimal("0.02"), CASH_QUANTUM),
        (Decimal("2.25"), CASH_QUANTUM),
        (Decimal("12.37"), CASH_QUANTUM),
        (Decimal("1234.56"), CASH_QUANTUM),
        (Decimal("0.005"), CASH_QUANTUM),  # a half cent: the quantum is subdivided
        (Decimal("7.125"), CASH_QUANTUM),
        (Decimal(1575), TOURNAMENT_QUANTUM),
        (Decimal(3020), TOURNAMENT_QUANTUM),
        (Decimal("37.5"), TOURNAMENT_QUANTUM),  # half-chip antes
        (Decimal("0.60"), Decimal("0.03")),  # a quantum that is no power of ten
    ],
)
def test_the_stacks_add_up_to_the_amount_exactly(amount, quantum) -> None:
    stacks = chip_stacks(amount, quantum)

    assert _total(stacks) == amount
    assert [stack.denomination for stack in stacks] == sorted((stack.denomination for stack in stacks), reverse=True)
    assert all(1 <= stack.count <= 4 for stack in stacks)


def test_the_ladder_is_1_5_25_100_500_in_units_of_the_quantum() -> None:
    stacks = chip_stacks(Decimal("6.31"), CASH_QUANTUM)

    assert [(stack.denomination, stack.count) for stack in stacks] == [
        (Decimal("5.00"), 1),
        (Decimal("1.00"), 1),
        (Decimal("0.25"), 1),
        (Decimal("0.05"), 1),
        (Decimal("0.01"), 1),
    ]


def test_a_tournament_counts_whole_chips() -> None:
    stacks = chip_stacks(Decimal(1575), TOURNAMENT_QUANTUM)

    assert composition_text(stacks) == "3 × 500, 3 × 25"


def test_side_pots_add_up_to_the_pot_drawn() -> None:
    pots = [Decimal("3.00"), Decimal("97.50"), Decimal("0.50")]

    assert _total(chip_stacks(sum(pots, Decimal(0)))) == Decimal("101.00")


def test_each_denomination_keeps_its_colour() -> None:
    first = {stack.denomination: stack.color for stack in chip_stacks(Decimal("6.31"))}
    second = {stack.denomination: stack.color for stack in chip_stacks(Decimal("31.06"))}

    assert all(first[value] == second[value] for value in first.keys() & second.keys())


def test_the_callers_decimal_precision_changes_nothing() -> None:
    expected = chip_stacks(Decimal("123456.78"))
    with localcontext() as context:
        context.prec = 3
        assert chip_stacks(Decimal("123456.78")) == expected


@pytest.mark.parametrize("amount", [Decimal(0), Decimal("-5"), Decimal("-0.01")])
def test_nothing_to_stack(amount) -> None:
    assert not chip_stacks(amount)


@pytest.mark.parametrize("amount", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_a_non_finite_amount_is_refused(amount) -> None:
    with pytest.raises(ValueError, match="amount must be finite"):
        chip_stacks(amount)


@pytest.mark.parametrize("quantum", [Decimal(0), Decimal("-0.01"), Decimal("NaN"), Decimal("Infinity")])
def test_a_quantum_must_be_finite_and_positive(quantum) -> None:
    with pytest.raises(ValueError, match="quantum must be finite and positive"):
        chip_stacks(Decimal(1), quantum)


def test_floats_are_refused() -> None:
    with pytest.raises(TypeError):
        chip_stacks(1.5)  # type: ignore[arg-type]


def test_values_print_without_trailing_zeros() -> None:
    assert denomination_text(Decimal("0.25")) == "0.25"
    assert denomination_text(Decimal("5.00")) == "5"
    assert denomination_text(Decimal(2500)) == "2500"
    assert composition_text(chip_stacks(Decimal("2.25"))) == "2 × 1, 1 × 0.25"


def test_a_tournament_hand_uses_whole_chips() -> None:
    assert replay_quantum(is_tournament=True) == Decimal(1)
    assert replay_quantum(is_tournament=False) == Decimal("0.01")
