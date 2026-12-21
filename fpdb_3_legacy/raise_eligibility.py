"""Decision-level raise eligibility shared by derived stats calculators.

This is deliberately conservative: the legacy action tuple does not retain
the full betting ledger (live commitments and last full raise), so an all-in
raise is treated as reopening action only for players who have not acted since
the most recent non-all-in raise. Fixed-limit caps and pot-limit max sizing
are not inferred here.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Sequence
from typing import Any


@dataclass(frozen=True)
class RaiseEligibility:
    can_raise: bool
    reason: str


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
    for action in actions:
        if len(action) < 2:
            continue
        player, word = str(action[0]), action[1]
        if word in {"folds", "fold"}:
            folded.add(player)
        is_all_in = bool(action[-1]) if len(action) >= 5 and isinstance(action[-1], bool) else False
        if is_all_in:
            all_in.add(player)
        if word in {"raises", "bets", "completes"}:
            if not is_all_in:
                acted_since_full_raise.clear()
            acted_since_full_raise.add(player)
        elif word in {"calls", "checks", "folds"}:
            acted_since_full_raise.add(player)
    if actor in folded or actor in all_in:
        return RaiseEligibility(False, "actor_cannot_act")
    responders = set(players) or {str(action[0]) for action in actions if len(action) >= 2}
    responders.difference_update(folded | all_in | {actor})
    if not responders:
        return RaiseEligibility(False, "no_responsive_opponent")
    if actor in acted_since_full_raise:
        return RaiseEligibility(False, "action_not_reopened")
    return RaiseEligibility(True, "raise_open")
