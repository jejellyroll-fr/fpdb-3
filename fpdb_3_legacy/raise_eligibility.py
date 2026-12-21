"""Decision-level raise eligibility shared by derived stats calculators.

This is deliberately conservative: the legacy action tuple does not retain
the full betting ledger (live commitments and last full raise), so an all-in
raise is treated as reopening action only for players who have not acted since
the most recent non-all-in raise. Fixed-limit caps and pot-limit max sizing
are not inferred here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


@dataclass(frozen=True)
class RaiseEligibility:
    can_raise: bool
    reason: str


def _is_all_in(action: Sequence[Any]) -> bool:
    return len(action) >= 4 and isinstance(action[-1], bool) and action[-1]


def _raise_size(action: Sequence[Any]) -> Decimal | None:
    if len(action) <= 2 or action[1] not in {"raises", "bets", "completes"}:
        return None
    try:
        # Parser tuples store the amount added at index 2. For a raise tuple
        # this is the raise increment; for an opening bet it seeds the minimum
        # full raise increment on the street.
        return Decimal(str(action[2]))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _is_short_all_in(action: Sequence[Any], last_full_raise: Decimal | None) -> bool:
    if not _is_all_in(action) or last_full_raise is None or action[1] != "raises":
        return False
    size = _raise_size(action)
    return size is None or size < last_full_raise


def _record_action(
    action: Sequence[Any],
    folded: set[str],
    all_in: set[str],
    acted: set[str],
    last_full_raise: Decimal | None,
    cumulative_short_raises: Decimal,
) -> tuple[Decimal | None, Decimal]:
    if len(action) < 2:
        return last_full_raise, cumulative_short_raises
    player, word = str(action[0]), action[1]
    if word in {"folds", "fold"}:
        folded.add(player)
    if _is_all_in(action):
        all_in.add(player)
    if word in {"raises", "bets", "completes"}:
        if _is_short_all_in(action, last_full_raise):
            raise_size = _raise_size(action)
            cumulative_short_raises += raise_size or Decimal(0)
            # Several short all-ins can cumulatively reopen action. Keep the
            # full-raise threshold unchanged for the next reopening cycle.
            if last_full_raise is not None and cumulative_short_raises >= last_full_raise:
                acted.clear()
                cumulative_short_raises = Decimal(0)
        else:
            acted.clear()
            raise_size = _raise_size(action)
            if raise_size is not None:
                last_full_raise = raise_size
            cumulative_short_raises = Decimal(0)
        acted.add(player)
    elif word in {"calls", "checks", "folds"}:
        acted.add(player)
    return last_full_raise, cumulative_short_raises


def _decision_reason(actor: str, folded: set[str], all_in: set[str], acted: set[str], responders: set[str]) -> str:
    if actor in folded or actor in all_in:
        return "actor_cannot_act"
    if not responders:
        return "no_responsive_opponent"
    if actor in acted:
        return "action_not_reopened"
    return "raise_open"


def classify_raise_eligibility(
    actions: Sequence[Sequence[Any]], actor: str, players: Sequence[str] = ()
) -> RaiseEligibility:
    """Classify a raise option immediately before the action by ``actor``.

    The sequence includes actions before the decision only. Folded and all-in
    opponents cannot respond. A player who has acted after the latest full
    raise cannot raise over a short all-in raise.
    """
    folded: set[str] = set()
    all_in: set[str] = set()
    acted_since_full_raise: set[str] = set()
    last_full_raise: Decimal | None = None
    cumulative_short_raises = Decimal(0)
    for action in actions:
        last_full_raise, cumulative_short_raises = _record_action(
            action, folded, all_in, acted_since_full_raise, last_full_raise, cumulative_short_raises
        )
    responders = set(players) or {str(action[0]) for action in actions if len(action) >= 2}
    responders.difference_update(folded | all_in | {actor})
    reason = _decision_reason(actor, folded, all_in, acted_since_full_raise, responders)
    return RaiseEligibility(reason == "raise_open", reason)
