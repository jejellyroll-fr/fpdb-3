"""Decision-time draw comparisons for #1500.

This module classifies a single decision from the #1498 pre-action context.
It deliberately returns no comparison for unknown exchange counts or multiway
states; callers must retain those observations as UNKNOWN/UNSUPPORTED.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from .draw_evidence import (
    MAX_DRAW_BY_VARIANT,
    EvidenceState,
    resolve_hero_draw,
    resolve_opponent_draw,
)

DrawCell = Literal["advantage", "disadvantage", "equal"]

RateState = Literal["ok", "unknown", "unsupported", "below_sample", "no_data"]

FOLD_UNKNOWN_REASONS = frozenset({
    "bettor_draw_unknown", "bettor_draw_missing", "bettor_draw_invalid",
    "bettor_draw_ambiguous", "bettor_round_unknown_or_mismatched",
    "facing_action_unknown", "fold_not_legal", "call_not_legal",
    "raise_not_legal", "raise_eligibility_unknown",
})


@dataclass(frozen=True)
class DrawDecisionResult:
    eligible: bool
    cell: DrawCell | None
    bet: bool
    pat_vs_draw: bool = False
    reason: str | None = None


@dataclass(frozen=True)
class DrawRateEstimate:
    """A rate that distinguishes a real zero from missing or thin evidence."""

    state: RateState
    rate: float | None
    numerator: int
    denominator: int
    unknown: int
    unsupported: int


def estimate_draw_rate(counts: Mapping[str, int], *, min_sample: int = 1) -> DrawRateEstimate:
    """Estimate one summarized rate without turning absent evidence into 0%."""
    minimum = max(1, int(min_sample))
    numerator = int(counts.get("numerator", 0))
    denominator = int(counts.get("denominator", 0))
    unknown = int(counts.get("unknown", 0))
    unsupported = int(counts.get("unsupported", 0))
    if denominator >= minimum:
        return DrawRateEstimate("ok", numerator / denominator, numerator, denominator, unknown, unsupported)
    if denominator > 0:
        state: RateState = "below_sample"
    elif unknown:
        state = "unknown"
    elif unsupported:
        state = "unsupported"
    else:
        state = "no_data"
    return DrawRateEstimate(state, None, numerator, denominator, unknown, unsupported)


def _heads_up_draw_bet_evidence(context, action_type: str) -> tuple[str | None, int | None]:
    """Return the rejection reason and the unique active opponent's draw count."""
    active_opponents = tuple(getattr(context, "active_opponents", ()))
    responders = getattr(context, "opponents_able_to_respond", None)
    variant = getattr(context, "variant", None)
    max_draw = MAX_DRAW_BY_VARIANT.get(variant) if isinstance(variant, str) else None
    to_call = getattr(context, "to_call", None)
    facing_action = getattr(context, "facing_action", None)
    can_check = getattr(context, "can_check", None)
    checks = (
        (to_call is None, "call_amount_unknown"),
        (to_call != 0 or facing_action is not None, "facing_wager"),
        (can_check is None, "check_eligibility_unknown"),
        (can_check is False, "cannot_check"),
        (len(active_opponents) != 1, "not_heads_up"),
        (responders is None, "response_eligibility_unknown"),
        (len(responders or ()) != 1, "no_single_responder"),
        (responders is not None and tuple(responders) != active_opponents, "response_eligibility_unknown"),
        (not isinstance(variant, str) or not variant.strip(), "draw_variant_unknown"),
        (max_draw is None, "variant_unsupported"),
    )
    reason = next((reason for rejected, reason in checks if rejected), None)
    if reason is not None:
        return reason, None

    own = resolve_hero_draw(context)
    if own.state != EvidenceState.KNOWN:
        if own.reason == "draw_round_unknown_or_mismatched":
            return "own_round_unknown", None
        count = getattr(context, "cards_drawn", None)
        if own.reason == "draw_missing" or (isinstance(count, int) and not isinstance(count, bool) and count < 0):
            return "own_draw_unknown", None
        return "own_draw_invalid", None

    opponent = resolve_opponent_draw(context, active_opponents[0])
    if opponent.state != EvidenceState.KNOWN:
        reason = {
            "draw_ambiguous": "opponent_draw_ambiguous",
            "draw_round_unknown_or_mismatched": "opponent_round_unknown_or_mismatched",
            "draw_invalid": "opponent_draw_invalid",
        }.get(opponent.reason or "", "opponent_draw_unknown")
        # Older projections use negative values to represent missing draws.
        counts = [count for player, count in getattr(context, "opponent_cards_drawn", ()) if player == active_opponents[0]]
        if len(counts) == 1 and isinstance(counts[0], int) and not isinstance(counts[0], bool) and counts[0] < 0:
            reason = "opponent_draw_unknown"
        return reason, None

    choice_checks = (
        (action_type not in {"bets", "checks"}, "not_open_bet_choice"),
        # A check and an opening bet are the two outcomes of one pre-action
        # choice. Apply the same legal opening-bet gate to both outcomes so a
        # check cannot disappear from the denominator while a bet remains.
        (getattr(context, "can_bet", None) is None, "bet_eligibility_unknown"),
        (getattr(context, "can_bet", None) is False, "cannot_bet"),
    )
    reason = next((reason for rejected, reason in choice_checks if rejected), None)
    return reason, opponent.count


def classify_heads_up_draw_bet(context, action_type: str) -> DrawDecisionResult:
    """Classify one heads-up open-bet/check decision using exact counts.

    A player is in the denominator only when they can check and are not
    facing a wager. Missing counts remain unknown; a multiway relation is not
    collapsed into a heads-up result.
    """
    reason, opponent_count = _heads_up_draw_bet_evidence(context, action_type)
    if reason is not None:
        return DrawDecisionResult(False, None, False, reason=reason)
    own_round = context.draw_number
    own = context.cards_drawn
    if own is None or own_round is None or opponent_count is None:
        return DrawDecisionResult(False, None, False, reason="draw_evidence_incomplete")
    # #1498 emits zero only for an explicit ``stands pat`` event; a zero
    # discard is normalized to UNKNOWN. Keep this canonical contract explicit.
    pat_vs_draw = own == 0 and opponent_count > 0
    if own < opponent_count:
        cell: DrawCell = "advantage"
    elif own > opponent_count:
        cell = "disadvantage"
    else:
        cell = "equal"
    return DrawDecisionResult(True, cell, action_type == "bets", pat_vs_draw=pat_vs_draw)


def fold_vs_pat(context, action_type: str) -> DrawDecisionResult:
    """Classify an observed response facing an explicit same-round PAT bet."""
    reason = _fold_vs_pat_rejection_reason(context, action_type)
    return DrawDecisionResult(reason is None, None, reason is None and action_type == "folds", reason=reason)


def _fold_vs_pat_rejection_reason(context, action_type: str) -> str | None:
    facing_player = getattr(context, "facing_player", None)
    to_call = getattr(context, "to_call", None)
    facing_action = getattr(context, "facing_action", None)
    checks = (
        (len(context.active_opponents) != 1, "not_heads_up"),
        (action_type not in {"folds", "calls", "raises"}, "not_response"),
        (to_call is not None and to_call <= 0, "not_facing_bet"),
        (to_call is None or facing_action is None, "facing_action_unknown"),
        (facing_action is not None and facing_action != "bets", "facing_action_not_opening_bet"),
        (facing_player not in context.active_opponents, "bettor_not_active"),
    )
    reason = next((reason for rejected, reason in checks if rejected), None)
    if reason is not None:
        return reason

    # Resolve identity, round, and count together. A dict of rounds loses
    # conflicting rows and can silently attach a PAT to the wrong draw.
    evidence = resolve_opponent_draw(context, facing_player)
    if evidence.state != EvidenceState.KNOWN:
        # Legacy projections use a present None for an unknown count.
        # Preserve its public exclusion reason while keeping absent rows distinct.
        if evidence.reason == "draw_missing" and not getattr(context, "draw_observations", ()):
            if any(name == facing_player and count is None for name, count in (getattr(context, "opponent_cards_drawn", ()) or ())):
                return "bettor_draw_unknown"
        return {
            "draw_ambiguous": "bettor_draw_ambiguous",
            "draw_missing": "bettor_draw_missing",
            "draw_invalid": "bettor_draw_invalid",
            "draw_round_unknown_or_mismatched": "bettor_round_unknown_or_mismatched",
            "draw_variant_unsupported": "variant_unsupported",
            "draw_player_not_active": "bettor_not_active",
        }.get(evidence.reason or "", "bettor_draw_unknown")
    if evidence.count != 0:
        return "bettor_not_pat"

    rights_checks = (
        # Fold vs Pat measures observed responses. A parsed raise is itself an
        # observed response even when the profile cannot reconstruct the
        # raise-rights opportunity. Keep that separate from the Raise Pat vs
        # Draw denominator, which requires a proven legal raise opportunity.
        # If the decision-time profile explicitly says a raise was impossible,
        # the hand history is contradictory and the response is UNKNOWN.
        (action_type == "folds" and getattr(context, "can_fold", None) is False, "fold_not_legal"),
        (action_type == "calls" and getattr(context, "can_call", None) is False, "call_not_legal"),
        (action_type == "raises" and getattr(context, "can_raise", None) is False, "raise_not_legal"),
    )
    return next((reason for rejected, reason in rights_checks if rejected), None)


def _opening_evidence_unknown(reason: str | None) -> bool:
    return reason in {
        "own_draw_unknown",
        "own_draw_invalid",
        "own_round_unknown",
        "opponent_draw_unknown",
        "opponent_draw_invalid",
        "opponent_draw_ambiguous",
        "opponent_round_unknown_or_mismatched",
        "draw_variant_unknown",
        "call_amount_unknown",
        "check_eligibility_unknown",
        "response_eligibility_unknown",
        "bet_eligibility_unknown",
    }


def _record_opening(current: dict[str, dict[str, int]], opening: DrawDecisionResult) -> None:
    names = ("bet_draw_advantage", "bet_draw_disadvantage", "bet_equal_draw", "bet_pat_vs_draw")
    if opening.eligible:
        metric = "bet_equal_draw" if opening.cell == "equal" else f"bet_draw_{opening.cell}"
        current[metric]["denominator"] += 1
        current[metric]["numerator"] += int(opening.bet)
        if opening.pat_vs_draw:
            current["bet_pat_vs_draw"]["denominator"] += 1
            current["bet_pat_vs_draw"]["numerator"] += int(opening.bet)
    elif _opening_evidence_unknown(opening.reason):
        for name in names:
            current[name]["unknown"] += 1
    else:
        for name in names:
            current[name]["unsupported"] += 1


def _record_fold_vs_pat(current: dict[str, dict[str, int]], response: DrawDecisionResult) -> None:
    if response.eligible:
        current["fold_vs_pat"]["denominator"] += 1
        current["fold_vs_pat"]["numerator"] += int(response.bet)
    elif response.reason in FOLD_UNKNOWN_REASONS:
        current["fold_vs_pat"]["unknown"] += 1
    else:
        current["fold_vs_pat"]["unsupported"] += 1


def summarize_heads_up_draw_decisions(decisions: Iterable[tuple[object, str]]) -> dict[str, dict[str, dict[str, int]]]:
    """Return counters partitioned by actual variant, with conditional denominators.

    Each input is one player decision paired with its observed action. Every
    bet frequency uses only decisions in its comparison cell; PAT-vs-Draw uses
    only explicitly observed PAT-versus-positive-draw decisions. No variants
    are pooled. Missing evidence is UNKNOWN; known out-of-scope decisions are
    recorded as UNSUPPORTED rather than silently dropped.
    """
    names = ("bet_draw_advantage", "bet_draw_disadvantage", "bet_equal_draw", "bet_pat_vs_draw")
    result: dict[str, dict[str, dict[str, int]]] = {}
    def bucket(variant: str) -> dict[str, dict[str, int]]:
        if variant not in result:
            result[variant] = {name: {"numerator": 0, "denominator": 0, "unknown": 0, "unsupported": 0} for name in names}
            result[variant]["fold_vs_pat"] = {"numerator": 0, "denominator": 0, "unknown": 0, "unsupported": 0}
        return result[variant]

    for context, action_type in decisions:
        variant = str(getattr(context, "variant", None) or "UNKNOWN")
        current = bucket(variant)
        _record_opening(current, classify_heads_up_draw_bet(context, action_type))
        _record_fold_vs_pat(current, fold_vs_pat(context, action_type))
    return result
