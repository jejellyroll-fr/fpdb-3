"""Decision-time draw comparisons for #1500.

This module classifies a single decision from the #1498 pre-action context.
It deliberately returns no comparison for unknown exchange counts or multiway
states; callers must retain those observations as UNKNOWN/UNSUPPORTED.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

DrawCell = Literal["advantage", "disadvantage", "equal"]

_MAX_DRAW_BY_VARIANT = {
    "27_td": 5,
    "a5_td": 5,
    "27_1draw": 5,
    "27_3draw": 5,
    "a5_1draw": 5,
    "a5_3draw": 5,
    "fivedraw": 5,
    "badugi": 4,
    "badacey": 5,
    "badeucey": 5,
}
RateState = Literal["ok", "unknown", "unsupported", "below_sample", "no_data"]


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
    own_round = context.draw_number
    active_opponents = tuple(getattr(context, "active_opponents", ()))
    opponent = active_opponents[0] if len(active_opponents) == 1 else None
    observations = tuple(getattr(context, "opponent_cards_drawn", ()))
    matching_counts = [count for player, count in observations if player == opponent]
    opponent_count = matching_counts[0] if len(matching_counts) == 1 else None
    matching_rounds = [
        draw_round for player, draw_round in getattr(context, "opponent_draw_rounds", ()) if player == opponent
    ]
    responders = getattr(context, "opponents_able_to_respond", None)
    variant = getattr(context, "variant", None)
    max_draw = _MAX_DRAW_BY_VARIANT.get(variant) if isinstance(variant, str) else None
    to_call = getattr(context, "to_call", None)
    facing_action = getattr(context, "facing_action", None)
    can_check = getattr(context, "can_check", None)
    checks = (
        (to_call is None, "call_amount_unknown"),
        (to_call != 0 or facing_action is not None, "facing_wager"),
        (can_check is None, "check_eligibility_unknown"),
        (can_check is False, "cannot_check"),
        (len(context.active_opponents) != 1, "not_heads_up"),
        (responders is None, "response_eligibility_unknown"),
        (len(responders or ()) != 1, "no_single_responder"),
        (responders is not None and tuple(responders) != active_opponents, "response_eligibility_unknown"),
        (not isinstance(variant, str) or not variant.strip(), "draw_variant_unknown"),
        (max_draw is None, "variant_unsupported"),
        (context.cards_drawn is None, "own_draw_unknown"),
        (isinstance(context.cards_drawn, int) and not isinstance(context.cards_drawn, bool) and context.cards_drawn < 0, "own_draw_unknown"),
        (
            max_draw is not None
            and (
                not isinstance(context.cards_drawn, int)
                or isinstance(context.cards_drawn, bool)
                or context.cards_drawn > max_draw
            ),
            "own_draw_invalid",
        ),
        (own_round is None, "own_round_unknown"),
        (len(matching_counts) > 1, "opponent_draw_ambiguous"),
        (opponent_count is None, "opponent_draw_unknown"),
        (isinstance(opponent_count, int) and not isinstance(opponent_count, bool) and opponent_count < 0, "opponent_draw_unknown"),
        (
            max_draw is not None
            and (
                not isinstance(opponent_count, int)
                or isinstance(opponent_count, bool)
                or opponent_count > max_draw
            ),
            "opponent_draw_invalid",
        ),
        (matching_rounds != [own_round], "opponent_round_unknown_or_mismatched"),
        (action_type not in {"bets", "checks"}, "not_open_bet_choice"),
        # A check and an opening bet are the two outcomes of one pre-action
        # choice. Apply the same legal opening-bet gate to both outcomes so a
        # check cannot disappear from the denominator while a bet remains.
        (getattr(context, "can_bet", None) is None, "bet_eligibility_unknown"),
        (getattr(context, "can_bet", None) is False, "cannot_bet"),
    )
    reason = next((reason for rejected, reason in checks if rejected), None)
    return reason, opponent_count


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
    faced_observations = [
        count for name, count in getattr(context, "opponent_cards_drawn", ()) if name == facing_player
    ]
    faced = faced_observations[0] if len(faced_observations) == 1 else None
    checks = (
        (len(context.active_opponents) != 1, "not_heads_up"),
        (action_type not in {"folds", "calls", "raises"}, "not_response"),
        (to_call is not None and to_call <= 0, "not_facing_bet"),
        (to_call is None or facing_action is None, "facing_action_unknown"),
        (facing_action is not None and facing_action != "bets", "facing_action_not_opening_bet"),
        (facing_player not in context.active_opponents, "bettor_not_active"),
        (len(faced_observations) > 1, "bettor_draw_ambiguous"),
        (faced is None or faced < 0, "bettor_draw_unknown"),
        (faced is not None and faced != 0, "bettor_not_pat"),
        (
            getattr(context, "draw_number", None) is None
            or dict(getattr(context, "opponent_draw_rounds", ())).get(facing_player)
            != context.draw_number,
            "bettor_round_unknown_or_mismatched",
        ),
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
    return next((reason for rejected, reason in checks if rejected), None)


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
    elif response.reason in {
        "bettor_draw_unknown",
        "bettor_draw_ambiguous",
        "bettor_round_unknown_or_mismatched",
        "facing_action_unknown",
        # A recorded action that conflicts with explicit legal rights is an
        # inconsistent history, not a valid unsupported opportunity.
        "fold_not_legal",
        "call_not_legal",
        "raise_not_legal",
        # Retain this legacy reason as UNKNOWN if an older caller supplies it.
        "raise_eligibility_unknown",
    }:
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
