"""Where the money sits on the replayer's felt, frame by frame (#949).

A real table keeps three kinds of money apart, and so does the replayer:

* the pot in the middle holds only what was collected at the end of earlier
  streets, split into a main pot and side pots once a player is all-in;
* the chips bet on the current street stay in front of their owner until the
  street ends -- never counted in the pot as well;
* at the end of the hand each winner's share sits in front of them ("Won"),
  and an uncalled bet goes back in front of its owner ("Returned") on the
  frame it is returned.

:func:`table_money` reads a replayer ``TableState`` and says what to draw;
``GuiReplayer`` decides where. Qt-free.

After thecrawler1's fork (thecrawler1/fpdb-3, branch ``personal``:
``replay_settled_pots`` in ``GuiReplayer.py``, commits 4a6d168, 096099b,
45fb2c5, ba75a24, 4206207).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

#: The kinds of money drawn in front of a seat.
BET = "bet"
RETURNED = "returned"
WON = "won"

#: The kinds of pot drawn in the middle.
POT = "pot"
MAIN = "main"
SIDE = "side"


@dataclass(frozen=True)
class Pot:
    """A pot in the middle: the only pot, the main pot, or side pot ``number``."""

    kind: str
    amount: Decimal
    number: int = 0


@dataclass(frozen=True)
class SeatMoney:
    """Money in front of a seat: a bet, a returned bet, or winnings."""

    name: str
    kind: str
    amount: Decimal


@dataclass(frozen=True)
class Stake:
    """What a player has in the settled pots, and whether it caps what they can win."""

    name: str
    settled: Decimal
    all_in: bool = False
    folded: bool = False


@dataclass(frozen=True)
class TableMoney:
    """Everything drawn on the felt for one frame."""

    pots: tuple[Pot, ...] = ()
    seats: tuple[SeatMoney, ...] = ()

    def in_front_of(self, name: str) -> tuple[SeatMoney, ...]:
        """The money in front of ``name``, bets first."""
        return tuple(money for money in self.seats if money.name == name)


def _boundaries(stakes: list[Stake]) -> list[Decimal]:
    """Where the pots split: each live all-in player's cap, then the most anyone put in."""
    caps = sorted({stake.settled for stake in stakes if stake.all_in and not stake.folded})
    top = max(stake.settled for stake in stakes)
    return caps if caps and caps[-1] >= top else [*caps, top]


def _layers(stakes: list[Stake]) -> list[tuple[Decimal, frozenset[str]]]:
    """The money between consecutive boundaries, and who can win it."""
    layers: list[tuple[Decimal, frozenset[str]]] = []
    floor = Decimal(0)
    for level in _boundaries(stakes):
        above = [stake for stake in stakes if stake.settled > floor]
        amount = sum((min(stake.settled, level) - floor for stake in above), Decimal(0))
        eligible = frozenset(stake.name for stake in above if not stake.folded)
        floor = level
        if amount > 0:
            layers.append((amount, eligible))
    return layers


def split_pots(stakes: Iterable[Stake]) -> list[Pot]:
    """The settled money as a main pot and side pots.

    A pot is capped by each player who is all-in and still in the hand: what
    others put in above that cap forms a side pot the all-in player cannot win.
    Folded players' money stays in the pots as dead money. Adjacent layers that
    the same players can win are one pot. Without any all-in cap, or with a
    single layer, it is one plain pot.
    """
    stakes = [stake for stake in stakes if stake.settled > 0]
    if not stakes:
        return []
    merged: list[tuple[Decimal, frozenset[str]]] = []
    for amount, eligible in _layers(stakes):
        if merged and merged[-1][1] == eligible:
            merged[-1] = (merged[-1][0] + amount, eligible)
        else:
            merged.append((amount, eligible))
    if len(merged) == 1:
        return [Pot(POT, merged[0][0])]
    return [Pot(MAIN, merged[0][0])] + [
        Pot(SIDE, amount, number) for number, (amount, _eligible) in enumerate(merged[1:], start=1)
    ]


def settled_stakes(state: Any) -> list[Stake]:
    """Each player's share of the pot collected so far: what left their stack, less their bet on this street.

    A player caps a pot once they are all-in with nothing left on this street:
    stack and bet both empty.
    """
    stakes = []
    for player in state.players.values():
        settled = player.startStack - player.stack - player.chips
        stakes.append(
            Stake(
                player.name,
                settled,
                all_in=player.stack == 0 and player.chips == 0,
                folded=bool(player.folded),
            )
        )
    return stakes


def settled_pots(state: Any) -> list[Pot]:
    """The pots in the middle of the table: only what earlier streets collected.

    One plain pot when the split does not add up to the state's own pot (money
    the replay tracks apart, such as a returned ante): the total is what must
    be right.
    """
    if getattr(state, "ended", False) or state.pot <= 0:
        return []
    pots = split_pots(settled_stakes(state))
    if sum((pot.amount for pot in pots), Decimal(0)) != state.pot:
        return [Pot(POT, Decimal(state.pot))]
    return pots


def table_money(state: Any) -> TableMoney:
    """What is on the felt at ``state``: the settled pots, and the money in front of each seat."""
    seats: list[SeatMoney] = []
    returned = getattr(state, "returned_now", {}) or {}
    ended = getattr(state, "ended", False)
    for player in state.players.values():
        if player.chips > 0:
            kind = WON if ended or player.action == "collected" else BET
            seats.append(SeatMoney(player.name, kind, Decimal(player.chips)))
        if returned.get(player.name, 0) > 0:
            seats.append(SeatMoney(player.name, RETURNED, Decimal(returned[player.name])))
    return TableMoney(tuple(settled_pots(state)), tuple(seats))
