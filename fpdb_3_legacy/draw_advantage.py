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
    opponent, opponent_count = context.opponent_cards_drawn[0] if len(context.active_opponents) == 1 else (None, None)
    checks = (
        (context.to_call != 0 or context.facing_action is not None or not context.can_check, "facing_wager"),
        (len(context.active_opponents) != 1, "not_heads_up"),
        (context.cards_drawn is None, "own_draw_unknown"),
        (own_round is None, "own_round_unknown"),
        (opponent_count is None, "opponent_draw_unknown"),
        (opponent_rounds.get(opponent) != own_round, "opponent_round_unknown_or_mismatched"),
        (action_type not in {"bets", "checks"}, "not_open_bet_choice"),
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
    if context.to_call <= 0 or context.facing_action is None:
        return DrawDecisionResult(False, None, False, reason="not_facing_bet")
    if action_type not in {"folds", "calls", "raises"}:
        return DrawDecisionResult(False, None, False, reason="not_response")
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


def summarize_heads_up_draw_decisions(decisions: Iterable[tuple[object, str]]) -> dict[str, dict[str, int]]:
    """Return Research-ready numerator/denominator/unknown counters.

    Each input is one player decision paired with its observed action. The four
    open-choice metrics share the same legal heads-up denominator but retain
    separate numerators. Fold-vs-pat uses only facing-bet decisions by a known
    pat bettor. Inputs rejected for missing draw/round evidence increment
    ``unknown`` once per decision, never once per opponent.
    """
    names = ("bet_draw_advantage", "bet_draw_disadvantage", "bet_equal_draw", "bet_pat_vs_draw")
    result = {name: {"numerator": 0, "denominator": 0, "unknown": 0} for name in names}
    result["fold_vs_pat"] = {"numerator": 0, "denominator": 0, "unknown": 0}
    for context, action_type in decisions:
        opening = classify_heads_up_draw_bet(context, action_type)
        if opening.eligible:
            for name in names:
                result[name]["denominator"] += 1
            if opening.bet and opening.cell:
                metric = "bet_equal_draw" if opening.cell == "equal" else f"bet_draw_{opening.cell}"
                result[metric]["numerator"] += 1
            if opening.bet and opening.pat_vs_draw:
                result["bet_pat_vs_draw"]["numerator"] += 1
        elif opening.reason in {
            "own_draw_unknown", "own_round_unknown", "opponent_draw_unknown",
            "opponent_round_unknown_or_mismatched",
        }:
            for name in names:
                result[name]["unknown"] += 1

        response = fold_vs_pat(context, action_type)
        if response.eligible:
            result["fold_vs_pat"]["denominator"] += 1
            result["fold_vs_pat"]["numerator"] += int(response.bet)
        elif response.reason in {"bettor_draw_unknown", "bettor_round_unknown_or_mismatched"}:
            result["fold_vs_pat"]["unknown"] += 1
    return result
