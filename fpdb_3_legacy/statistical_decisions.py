"""Opt-in statistical projections over existing factual and legal decisions.

These contracts are independent of PT4 and do not change persisted counters.
"""

from __future__ import annotations

from dataclasses import dataclass

from fpdb_3_legacy.player_situations import DecisionContext, PlayerSituation


@dataclass(frozen=True)
class FoldAfterOpenDecision:
    """One Fold-to-3Bet-after-open projection, retaining its source facts."""

    situation: PlayerSituation
    legality: DecisionContext | None
    event: bool | None
    opportunity: bool | None
    exclusion_reason: str | None

    @property
    def can_raise(self) -> bool | None:
        """Raise rights are independent of the ability to fold."""
        return self.legality.can_raise if self.legality is not None else None


def fold_to_3bet_after_open(situation: PlayerSituation, legality: DecisionContext | None) -> FoldAfterOpenDecision:
    """Project an opener facing the third bet, using the existing situation rules.

    A fold opportunity requires a supported legal fold. Missing legal evidence
    stays unknown. A legal raise is not required for a fold opportunity.
    This is a separate opt-in contract, not the historical f_3bet or PT4.
    """
    if legality is not None and (legality.hand_id, legality.player_id, legality.street, legality.action_no) != (
        situation.hand_id,
        situation.player,
        situation.street,
        situation.action_no,
    ):
        raise ValueError("situation and legal decision identities differ")

    if situation.street != 0 or not {"facing_3bet", "opener_vs_3bet"}.issubset(situation.labels):
        return FoldAfterOpenDecision(situation, legality, False, False, "OUTSIDE_CONTRACT")
    if situation.game != "holdem" or situation.limit_type != "nl":
        return FoldAfterOpenDecision(situation, legality, None, None, "UNSUPPORTED_BETTING_STRUCTURE")
    if legality is None or legality.can_fold is None or not legality.rule_provenance:
        return FoldAfterOpenDecision(situation, legality, None, None, "LEGALITY_UNKNOWN")
    if not legality.can_fold:
        return FoldAfterOpenDecision(situation, legality, False, False, "FOLD_UNAVAILABLE")
    if situation.response not in {"fold", "call", "raise", "bet", "complete"}:
        return FoldAfterOpenDecision(situation, legality, None, None, "RESPONSE_UNKNOWN")
    return FoldAfterOpenDecision(situation, legality, situation.response == "fold", True, None)
