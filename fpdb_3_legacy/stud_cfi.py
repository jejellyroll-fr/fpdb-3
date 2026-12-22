"""Decision-level Study completion opportunity classifier (#1501).

This module deliberately returns hand-local observations rather than touching
legacy position/steal counters. It handles the first-in window on third street;
door-rank conditioning and full HUD aggregation are separate consumers.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class StudCFIDecision:
    player: str
    action_index: int
    action: str
    opportunity: bool | None
    completed: bool
    reason: str


@dataclass(frozen=True)
class StudCFIRate:
    numerator: int
    denominator: int
    unknown: int

    @property
    def value(self) -> float | None:
        return self.numerator / self.denominator if self.denominator else None


def stud_cfi_decisions(
    actions: Sequence[Sequence[Any]],
    *,
    variant: str,
    legal_decisions: Mapping[int, Any] | None = None,
) -> tuple[StudCFIDecision, ...] | None:
    """Return first-in completion choices from one ordered THIRD-street list.

    A forced ``bringin`` is not a voluntary decision. Fold choices leave the
    first-in window open; the first voluntary call or completion closes it, so
    later completions after a limper are excluded. An observed completion
    proves the actor had an opportunity; other choices require the optional
    rule timeline. Missing raise legality remains UNKNOWN, not a zero chance.
    ``None`` means unsupported variant or malformed action input.
    """
    if variant.lower() not in {"7stud", "studhi", "stud_high", "studhilo", "stud8", "razz"}:
        return None
    if not actions:
        return None

    result: list[StudCFIDecision] = []
    first_in_open = True
    for action_index, raw in enumerate(actions):
        if len(raw) < 2:
            return None
        player, action = str(raw[0]), str(raw[1]).lower().replace(" ", "")
        if action in {"bringin", "ante", "posts"}:
            continue
        if not first_in_open:
            continue
        if action in {"fold", "folds", "call", "calls", "complete", "completes", "raise", "raises"}:
            completion = action in {"complete", "completes"}
            legal = (legal_decisions or {}).get(action_index)
            can_complete = legal if isinstance(legal, bool) else getattr(legal, "can_raise", None)
            opportunity = True if completion else can_complete
            result.append(
                StudCFIDecision(
                    player=player,
                    action_index=action_index,
                    action=action,
                    opportunity=opportunity,
                    completed=completion,
                    reason="first_in_completion_choice",
                )
            )
            if action in {"call", "calls", "complete", "completes"}:
                first_in_open = False
    return tuple(result)


def summarize_stud_cfi(decisions: Sequence[StudCFIDecision] | None) -> StudCFIRate:
    """Reconcile a first-in ledger without turning unknown into zero."""
    if decisions is None:
        return StudCFIRate(0, 0, 1)
    return StudCFIRate(
        numerator=sum(decision.completed for decision in decisions if decision.opportunity is True),
        denominator=sum(decision.opportunity is True for decision in decisions),
        unknown=sum(decision.opportunity is None for decision in decisions),
    )
