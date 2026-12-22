"""Decision-time draw comparisons for #1500.

This module classifies a single decision from the #1498 pre-action context.
It deliberately returns no comparison for unknown exchange counts or multiway
states; callers must retain those observations as UNKNOWN/UNSUPPORTED.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

DrawCell = Literal["advantage", "disadvantage", "equal"]


@dataclass(frozen=True)
class DrawDecisionResult:
    eligible: bool
    cell: DrawCell | None
    bet: bool
    pat_vs_draw: bool = False
    reason: str | None = None


def _heads_up_draw_bet_rejection_reason(context, action_type: str) -> str | None:
    own_round = context.draw_number
    opponent_rounds = dict(getattr(context, "opponent_draw_rounds", ()))
    opponent, opponent_count = context.opponent_cards_drawn[0] if len(context.active_opponents) == 1 and len(context.opponent_cards_drawn) == 1 else (None, None)
    checks = (
        (context.to_call != 0 or context.facing_action is not None or not context.can_check, "facing_wager"),
        (len(context.active_opponents) != 1, "not_heads_up"),
        (getattr(context, "opponents_able_to_respond", None) is None, "response_eligibility_unknown"),
        (len(getattr(context, "opponents_able_to_respond", ()) or ()) != 1, "no_single_responder"),
        (context.cards_drawn is None, "own_draw_unknown"),
        (own_round is None, "own_round_unknown"),
        (opponent_count is None, "opponent_draw_unknown"),
        (opponent_rounds.get(opponent) != own_round, "opponent_round_unknown_or_mismatched"),
        (action_type not in {"bets", "checks"}, "not_open_bet_choice"),
        (action_type == "checks" and getattr(context, "can_bet", None) is None, "bet_eligibility_unknown"),
        (action_type == "checks" and getattr(context, "can_bet", None) is False, "cannot_bet"),
    )
    return next((reason for rejected, reason in checks if rejected), None)


def classify_heads_up_draw_bet(context, action_type: str) -> DrawDecisionResult:
    """Classify one heads-up open-bet/check decision using exact counts.

    A player is in the denominator only when they can check and are not
    facing a wager. Missing counts remain unknown; a multiway relation is not
    collapsed into a heads-up result.
    """
    reason = _heads_up_draw_bet_rejection_reason(context, action_type)
    if reason is not None:
        return DrawDecisionResult(False, None, False, reason=reason)
    own_round = context.draw_number
    _, opponent_count = context.opponent_cards_drawn[0]
    own = context.cards_drawn
    if own is None or own_round is None or opponent_count is None:
        return DrawDecisionResult(False, None, False, reason="draw_evidence_incomplete")
    # #1498 emits zero only for an explicit ``stands pat`` event; a zero
    # discard is normalized to UNKNOWN. Keep this canonical contract explicit.
    pat_vs_draw = own == 0 and opponent_count > 0
    if own < opponent_count:
        cell = "advantage"
    elif own > opponent_count:
        cell = "disadvantage"
    else:
        cell = "equal"
    return DrawDecisionResult(True, cell, action_type == "bets", pat_vs_draw=pat_vs_draw)


def fold_vs_pat(context, action_type: str) -> DrawDecisionResult:
    """Recognize a fold facing a known pat bettor, without guessing missing draws."""
    if len(context.active_opponents) != 1:
        return DrawDecisionResult(False, None, False, reason="not_heads_up")
    if context.to_call <= 0 or context.facing_action is None:
        return DrawDecisionResult(False, None, False, reason="not_facing_bet")
    if action_type not in {"folds", "calls", "raises"}:
        return DrawDecisionResult(False, None, False, reason="not_response")
    if getattr(context, "facing_player", None) not in context.active_opponents:
        return DrawDecisionResult(False, None, False, reason="bettor_not_active")
    faced = next(
        (count for name, count in context.opponent_cards_drawn if name == context.facing_player),
        None,
    )
    if faced is None:
        return DrawDecisionResult(False, None, False, reason="bettor_draw_unknown")
    if faced != 0:
        return DrawDecisionResult(False, None, False, reason="bettor_not_pat")
    if getattr(context, "draw_number", None) is None or dict(
        getattr(context, "opponent_draw_rounds", ())
    ).get(context.facing_player) != context.draw_number:
        return DrawDecisionResult(False, None, False, reason="bettor_round_unknown_or_mismatched")
    return DrawDecisionResult(True, None, action_type == "folds")


def _opening_evidence_unknown(reason: str | None) -> bool:
    return reason in {
        "own_draw_unknown",
        "own_round_unknown",
        "opponent_draw_unknown",
        "opponent_round_unknown_or_mismatched",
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
    elif response.reason in {"bettor_draw_unknown", "bettor_round_unknown_or_mismatched"}:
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
