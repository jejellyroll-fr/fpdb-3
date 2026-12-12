"""The chip stacks of a tournament, hand after hand: what the replayer's chip graphs plot (#1013).

A pure function over the loaded hands: no Qt, no database. For each hand where
the hero sat, three figures taken from the stacks at the start of the hand: the
hero's, the table's average and the table's largest. The x axis is the rank of
the hand among those given, ordered by start time (hand id breaks a tie: ids
follow the import order, not the play order), so a hand that was played
without the hero leaves no gap in the curve.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


@dataclass(frozen=True)
class ChipSeries:
    """The curves of a tournament: parallel lists, one entry per hand the hero played."""

    hero: str
    hand_ids: tuple[int, ...]
    hand_numbers: tuple[int, ...]  # 1-based rank of each hand among all those loaded
    hero_stacks: tuple[float, ...]
    avg_stacks: tuple[float, ...]
    max_stacks: tuple[float, ...]

    def __len__(self) -> int:
        return len(self.hand_ids)

    def number_for(self, hand_id: int) -> int | None:
        """The x position of a hand, or None when the hero did not play it."""
        try:
            return self.hand_numbers[self.hand_ids.index(int(hand_id))]
        except ValueError:
            return None

    def hand_id_at(self, hand_number: float) -> int | None:
        """The hand nearest to an x position, or None when the curves are empty."""
        if not self.hand_ids:
            return None
        nearest = min(range(len(self.hand_numbers)), key=lambda i: abs(self.hand_numbers[i] - hand_number))
        return self.hand_ids[nearest]


def _stacks_of(hand: Any) -> dict[str, float]:
    """The stack of every player at the start of the hand, by name."""
    stacks: dict[str, float] = {}
    for player in getattr(hand, "players", None) or []:
        try:
            stacks[str(player[1])] = float(Decimal(str(player[2])))
        except (IndexError, TypeError, ValueError, InvalidOperation):
            continue
    return stacks


def _play_order(item: tuple[int, Any]) -> tuple[float, int]:
    """Sort key of a hand: when it started, then its id."""
    hand_id, hand = item
    started = getattr(hand, "startTime", 0)
    try:
        moment = started.timestamp() if hasattr(started, "timestamp") else float(started or 0)
    except (OverflowError, OSError, TypeError, ValueError):
        moment = 0.0
    return (moment, int(hand_id))


def build_chip_series(hands: Mapping[int, Any], hero_for: Callable[[Any], str | None]) -> ChipSeries | None:
    """The curves of the loaded hands, or None when the hero sat in none of them.

    ``hands`` maps a hand id to its parsed hand; ``hero_for`` gives the hero of
    one hand (the hero is per site, so it is asked hand by hand).
    """
    hand_ids: list[int] = []
    numbers: list[int] = []
    hero_stacks: list[float] = []
    avg_stacks: list[float] = []
    max_stacks: list[float] = []
    hero_name = ""
    for number, (hand_id, hand) in enumerate(sorted(hands.items(), key=_play_order), start=1):
        hero = hero_for(hand)
        stacks = _stacks_of(hand)
        if not hero or hero not in stacks:
            continue
        hero_name = hero
        hand_ids.append(int(hand_id))
        numbers.append(number)
        hero_stacks.append(stacks[hero])
        avg_stacks.append(sum(stacks.values()) / len(stacks))
        max_stacks.append(max(stacks.values()))
    if not hand_ids:
        return None
    return ChipSeries(
        hero=hero_name,
        hand_ids=tuple(hand_ids),
        hand_numbers=tuple(numbers),
        hero_stacks=tuple(hero_stacks),
        avg_stacks=tuple(avg_stacks),
        max_stacks=tuple(max_stacks),
    )
