"""Synthetic preflop Fold-to-3Bet contract probes, independent of FPDB statistics.

Input actions must have independently verified order, roles and amounts. This
module evaluates decisions, not native PT4 flags. The existing betting oracle
supplies factual rights. Unsupported or incomplete input produces UNKNOWN.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from tools.pt4_betting_oracle import PROFILE, Action, Decision, Money, reconstruct


@dataclass(frozen=True)
class FoldDecision:
    player: str
    role: str
    action: str
    squeeze: bool
    rights: Decision

    @property
    def facing_opportunity(self) -> bool:
        return True

    @property
    def facing_event(self) -> bool:
        return self.action == "fold"

    @property
    def after_open_opportunity(self) -> bool:
        return self.role == "OPENER"

    @property
    def after_open_event(self) -> bool:
        return self.after_open_opportunity and self.facing_event

    @property
    def after_call_opportunity(self) -> bool:
        return self.role == "CALLER"

    @property
    def after_call_event(self) -> bool:
        return self.after_call_opportunity and self.facing_event

    @property
    def cold_fold_event(self) -> bool:
        return self.role == "CALLER" and self.facing_event


@dataclass(frozen=True)
class FoldAudit:
    status: str
    decisions: tuple[FoldDecision, ...]
    reason: str | None = None


def audit_fold_to_3bet(
    stacks: Mapping[str, Money],
    actions: Sequence[Action],
    *,
    big_blind: Money,
    complete: bool,
    profile: str = PROFILE,
) -> FoldAudit:
    """Project decisions facing the second raise under an explicit contract.

    OPENER means the first raiser, CALLER means a previously uninvested player
    who called that opening raise before the second raise, and UNINVESTED
    means no prior voluntary action. Other prior action is PRIOR_VOLUNTARY.
    Forced posts do not count as calls.
    No projection to the PT4 definition is made.
    """
    if not complete:
        return FoldAudit("UNKNOWN", (), "incomplete or ambiguous source")
    try:
        rights = reconstruct(stacks, actions, big_blind=big_blind, profile=profile)
    except ValueError as exc:
        return FoldAudit("UNKNOWN", (), str(exc))

    voluntary = [a for a in actions if a.kind not in {"blind", "ante", "dead", "return"}]
    opener = None
    callers: set[str] = set()
    acted: set[str] = set()
    squeeze = False
    result = []
    for action, decision in zip(voluntary, rights, strict=True):
        if decision.raise_level == 2 and decision.call_price > 0 and decision.active:
            role = (
                "OPENER"
                if action.player == opener
                else "CALLER"
                if action.player in callers
                else "PRIOR_VOLUNTARY"
                if action.player in acted
                else "UNINVESTED"
            )
            result.append(FoldDecision(action.player, role, action.kind, squeeze, decision))
        if decision.raise_level == 0 and action.kind in {"raise", "bet"}:
            opener = action.player
        elif decision.raise_level == 1:
            if action.kind == "call" and action.player != opener and action.player not in acted:
                callers.add(action.player)
            elif action.kind in {"raise", "bet"}:
                squeeze = bool(callers)
        acted.add(action.player)
    return FoldAudit("RECONSTRUCTED", tuple(result))
