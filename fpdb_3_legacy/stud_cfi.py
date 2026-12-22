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
        if not self.denominator or self.unknown:
            return None
        return self.numerator / self.denominator


def stud_cfi_decisions(
    actions: Sequence[Sequence[Any]],
    *,
    variant: str,
    action_nos: Sequence[int] | None = None,
    street_index: int | None = None,
    small_bet: int | None = None,
    full_completion_legal: Mapping[tuple[int, int], bool | None] | None = None,
) -> tuple[StudCFIDecision, ...] | None:
    """Return first-in completion choices from one ordered THIRD-street list.

    A forced ``bringin`` is not a voluntary decision. Fold choices leave the
    first-in window open; the first voluntary call or completion closes it, so
    later completions after a limper are excluded. A native ``raises`` row is
    treated as a completion only when its explicit raiseTo equals the known
    small-bet amount and a bring-in exists earlier on this street. Other
    choices require a separate full-completion legality fact; ``can_raise``
    alone does not prove the stack can reach the full completion amount.
    ``full_completion_legal`` is keyed by ``(HandsActions.street, actionNo)``,
    never a local street-list offset. Its value must mean that the player can
    fund a full completion, not merely that a raise is reopened. Missing
    sizing/stack facts remain UNKNOWN.
    ``None`` means unsupported variant or malformed action input.
    """
    if variant.lower() not in {"7stud", "studhi", "stud_high", "studhilo", "stud8", "razz"}:
        return None
    if not actions or (action_nos is not None and len(action_nos) != len(actions)):
        return None

    result: list[StudCFIDecision] = []
    first_in_open = True
    for action_index, raw in enumerate(actions):
        if len(raw) < 2:
            return None
        action_no = action_nos[action_index] if action_nos is not None else action_index
        player, action = str(raw[0]), str(raw[1]).lower().replace(" ", "")
        if action in {"bringin", "bring-in", "ante", "antes", "post", "posts"}:
            continue
        if not first_in_open:
            continue
        if action in {"fold", "folds", "call", "calls", "complete", "completes", "raise", "raises"}:
            explicit_completion = action in {"complete", "completes"}
            native_completion = (
                action in {"raise", "raises"}
                and small_bet is not None
                and len(raw) >= 4
                and raw[3] is not None
                and int(raw[3]) == small_bet
                and any(
                    str(prior[1]).lower().replace(" ", "") in {"bringin", "bring-in"}
                    for prior in actions[:action_index]
                )
            )
            completion = explicit_completion or native_completion
            key = (street_index, action_no) if street_index is not None else None
            can_complete = (full_completion_legal or {}).get(key) if key is not None else None
            opportunity = True if completion else can_complete
            result.append(
                StudCFIDecision(
                    player=player,
                    action_index=action_no,
                    action=action,
                    opportunity=opportunity,
                    completed=completion,
                    reason="first_in_completion_choice",
                )
            )
            if action in {"call", "calls", "complete", "completes", "raise", "raises"}:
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
