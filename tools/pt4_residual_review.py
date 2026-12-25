"""Classify independent betting rights only after explicit evidence gates."""

from __future__ import annotations

from dataclasses import dataclass

from tools.pt4_betting_oracle import Decision


@dataclass(frozen=True)
class Review:
    """A legal classification is separate from statistical equivalence."""

    legal_state: str
    evidence_status: str
    definition_status: str = "UNVERIFIED"


def classify(
    decision: Decision | None,
    *,
    alignment_verified: bool,
    source_verified: bool,
    profile_verified: bool,
) -> Review:
    """Classify a reconstructed decision, retaining missing evidence gates.

    The caller must establish the gates from independent source evidence.
    These booleans are assertions by the caller, not proof by this function.
    """
    if not alignment_verified:
        return Review("UNRESOLVED_ALIGNMENT", "UNRESOLVED")
    if not source_verified or decision is None:
        return Review("MISSING_SOURCE_DATA", "UNAVAILABLE")
    if not profile_verified:
        return Review("UNSUPPORTED_RULE_PROFILE", "UNVERIFIED")
    if not decision.active:
        state = "NO_DECISION"
    elif not decision.reopened:
        state = "ACTION_NOT_REOPENED"
    elif not decision.responsive_opponent:
        state = "NO_RESPONSIVE_OPPONENT"
    elif not decision.can_raise:
        state = "INSUFFICIENT_STACK"
    elif decision.can_full_raise:
        state = "FULL_RAISE_AVAILABLE"
    elif decision.can_short_all_in:
        state = "SHORT_ALL_IN_ONLY"
    else:
        raise ValueError("inconsistent decision rights")
    return Review(state, "VERIFIED")
