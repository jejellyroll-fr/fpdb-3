"""Opening bet choices against multiple active Draw opponents (#1500)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .draw_advantage_matrix import MultiwayOutcome, classify_multiway
from .draw_evidence import EvidenceState, resolve_hero_draw, resolve_opponent_draw


@dataclass(frozen=True)
class MultiwayOpening:
    state: str
    outcome: MultiwayOutcome | None
    bet: bool | None
    reason: str | None = None


def classify_multiway_opening(context: Any, action: str) -> MultiwayOpening:
    """Classify one bet/check choice against every active opponent.

    A missing opponent count or unproven betting right leaves the decision
    unknown. Ties and mixed comparisons have their own categories.
    """
    if action not in {"bets", "checks"}:
        return MultiwayOpening("unsupported", None, None, "not_open_bet_choice")
    active = tuple(getattr(context, "active_opponents", ()) or ())
    if len(active) < 2 or len(set(active)) != len(active) or getattr(context, "player_id", None) in active:
        return MultiwayOpening("unsupported", None, None, "not_multiway")
    to_call = getattr(context, "to_call", None)
    if to_call is None:
        return MultiwayOpening("unknown", None, None, "call_amount_unknown")
    if to_call != 0 or getattr(context, "facing_action", None) is not None:
        return MultiwayOpening("unsupported", None, None, "facing_wager")
    can_check, can_bet = getattr(context, "can_check", None), getattr(context, "can_bet", None)
    if can_check is False or can_bet is False:
        return MultiwayOpening("unsupported", None, None, "opening_unavailable")
    responders = getattr(context, "opponents_able_to_respond", None)
    if responders is not None and (not responders or not set(responders).issubset(active)):
        return MultiwayOpening("unsupported", None, None, "no_responsive_opponent")

    hero = resolve_hero_draw(context)
    opponents = {player: resolve_opponent_draw(context, player) for player in active}
    outcome = classify_multiway(hero.count, {player: row.count for player, row in opponents.items()}, context.variant)
    if hero.state != EvidenceState.KNOWN or outcome == MultiwayOutcome.UNKNOWN:
        return MultiwayOpening("unknown", None, None, "draw_evidence_unknown")
    if can_check is not True or can_bet is not True or responders is None:
        return MultiwayOpening("unknown", outcome, None, "opening_right_unknown")
    return MultiwayOpening("eligible", outcome, action == "bets")
