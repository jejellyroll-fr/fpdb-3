"""Exact chip stacks for the replayer's bets and pots (#948).

The replayer printed every bet and pot as a number in a dark pill: exact, but
nothing on the felt looked like chips, and a pot was hard to compare with a bet
at a glance. :func:`chip_stacks` turns an amount into stacks of chips by
denomination, for ``ReplayCanvas`` to draw beside the amount it still prints.

Denominations follow a 1, 5, 25, 100, 500, 2,500, 10,000... ladder, in units of
the hand's quantum: a cent for cash games, one chip for tournaments. An amount
finer than the quantum subdivides it, so the stacks always add up to the amount
exactly. All the arithmetic is on integers taken from the ``Decimal`` digits,
never on floats and never through the caller's ``Decimal`` context.

The chips keep their physical values when the replayer counts amounts in big
blinds (#824): only the printed total changes.

Qt-free. Ported from thecrawler1's fork (thecrawler1/fpdb-3, branch
``personal``, ``fpdb_3_legacy/replayer_chips.py``, commit 91d131a).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from math import gcd, log

#: A cent for cash games: the stacks of a 0.05/0.10 game start at 0.01.
CASH_QUANTUM = Decimal("0.01")
#: One chip for tournaments.
TOURNAMENT_QUANTUM = Decimal(1)

#: White, red, green, charcoal, purple and gold, repeated for larger values: one
#: colour per rung of the ladder, whatever the theme.
CHIP_COLORS: tuple[str, ...] = ("#dedbd2", "#a94f4f", "#527b59", "#343434", "#79618c", "#b29a58")


@dataclass(frozen=True)
class ChipStack:
    """``count`` chips of ``denomination`` each, in the hand's own units."""

    denomination: Decimal
    count: int
    color: str

    @property
    def value(self) -> Decimal:
        """What the stack is worth."""
        return self.denomination * self.count


def _coefficient(value: Decimal) -> int:
    coefficient = 0
    for digit in value.as_tuple().digits:
        coefficient = coefficient * 10 + digit
    return coefficient


def _exponent(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):  # 'n', 'N' or 'F': not finite
        raise ValueError("a finite Decimal has an integer exponent")
    return exponent


def chip_color(denomination: Decimal, quantum: Decimal = CASH_QUANTUM) -> str:
    """The colour of a chip, from its value alone.

    Its rung on the 1, 5, 25, 100, 500... ladder of ``quantum`` (the nearest
    power of five of value / quantum, which lands on each rung), so a 1.00 chip
    keeps its colour when an amount like 1.002 subdivides the unit and puts that
    chip on another index of the finer ladder. Chips finer than the quantum take
    the colours below it, cyclically.
    """
    rung = round(log(float(denomination / quantum), 5))
    return CHIP_COLORS[rung % len(CHIP_COLORS)]


def chip_stacks(amount: Decimal, quantum: Decimal = CASH_QUANTUM) -> list[ChipStack]:
    """``amount`` as stacks of chips, largest denomination first.

    Denominations are 1, 5, 25, 100, 500, 2,500, ... times the quantum, subdivided
    when the amount needs a finer unit. A non-positive amount has no stacks.

    Raises:
        TypeError: ``amount`` or ``quantum`` is not a ``Decimal``.
        ValueError: ``amount`` is not finite, or ``quantum`` is not finite and positive.
    """
    if not isinstance(amount, Decimal) or not isinstance(quantum, Decimal):
        raise TypeError("amount and quantum must be Decimal values")
    if not quantum.is_finite() or quantum <= 0:
        raise ValueError("quantum must be finite and positive")
    if not amount.is_finite():
        raise ValueError("amount must be finite")
    if amount <= 0:
        return []

    # Integer units at the finer of the two exponents.
    amount_exponent = _exponent(amount)
    quantum_exponent = _exponent(quantum)
    exponent = min(amount_exponent, quantum_exponent)
    remaining = _coefficient(amount) * 10 ** (amount_exponent - exponent)
    quantum_units = _coefficient(quantum) * 10 ** (quantum_exponent - exponent)
    unit = gcd(remaining, quantum_units)  # the quantum, subdivided if the amount needs it
    remaining //= unit

    ladder = [1]
    while ladder[-1] <= remaining:
        ladder.append(ladder[-1] * (4 if len(ladder) % 3 == 0 else 5))

    stacks = []
    for index in range(len(ladder) - 2, -1, -1):
        count, remaining = divmod(remaining, ladder[index])
        if count:
            digits = Decimal(ladder[index] * unit).as_tuple().digits
            denomination = Decimal((0, digits, exponent))
            stacks.append(ChipStack(denomination, count, chip_color(denomination, quantum)))
    return stacks


def denomination_text(denomination: Decimal) -> str:
    """A chip's value as printed on it: ``0.25``, ``5``, ``2500`` -- no trailing zeros."""
    text = format(denomination, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def composition_text(stacks: list[ChipStack]) -> str:
    """The stacks for a tooltip: ``2 × 1, 1 × 0.25``."""
    return ", ".join(f"{stack.count} × {denomination_text(stack.denomination)}" for stack in stacks)


def replay_quantum(is_tournament: bool) -> Decimal:
    """The chip unit of a replayed hand: one chip in a tournament, a cent at a cash table."""
    return TOURNAMENT_QUANTUM if is_tournament else CASH_QUANTUM
