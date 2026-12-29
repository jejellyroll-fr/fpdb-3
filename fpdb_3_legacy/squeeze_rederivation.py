"""Read-only squeeze reconstruction from a verified NLHE action prefix.

This module does not write database rows or certify historical source identity.
Callers must separately verify saved actions and player identities before using
its result in any repair plan.
"""

from dataclasses import dataclass
from typing import Any

from fpdb_3_legacy.raise_eligibility import BettingDecision, _decision_source_context, hand_decision_timeline


class UnsupportedSqueezeEvidence(ValueError):
    """The source cannot establish the squeeze decisions safely."""


@dataclass(frozen=True)
class SqueezeFlags:
    chance: bool
    done: bool


def _can_raise(decision: BettingDecision) -> bool:
    if decision.can_raise is None:
        raise UnsupportedSqueezeEvidence("unknown_reopening_policy")
    return decision.can_raise and decision.remaining_stack > decision.to_call and bool(decision.responders)


def _verified_timeline(hand: Any):
    game = getattr(hand, "gametype", None)
    if not isinstance(game, dict) or (game.get("base"), game.get("category"), game.get("limitType")) != (
        "hold", "holdem", "nl"
    ):
        raise UnsupportedSqueezeEvidence("unsupported_betting_structure")
    timeline = hand_decision_timeline(hand)
    if timeline.decisions is None:
        raise UnsupportedSqueezeEvidence(timeline.unsupported_reason or "invalid_hand_state")
    source = _decision_source_context(hand)
    if (timeline.participation_provenance != "source_seats" or source is None
            or len(source[3]) != len(getattr(hand, "_source_seats", ()))):
        raise UnsupportedSqueezeEvidence("unverified_source_seats")
    return timeline


def rederive_nlhe_squeeze(hand: Any) -> dict[str, SqueezeFlags]:
    """Reconstruct per-player squeeze flags without reading stored statistics.

    Only supported NLHE hands with verified source seats are accepted. The
    timeline evaluates each action before its outcome is applied. A squeeze
    opportunity follows an opening raise and at least one caller, and ends
    when the next aggressive action occurs.
    """
    timeline = _verified_timeline(hand)
    players = [player[1] for player in hand.players]
    if len(set(players)) != len(players):
        raise UnsupportedSqueezeEvidence("duplicate_player")
    flags = {player: SqueezeFlags(False, False) for player in players}
    street = hand.actionStreets[1]
    opened = called_open = False
    for index, action in enumerate(hand.actions.get(street, ())):
        player, kind = action[:2]
        decision = timeline.decisions.get((street, index))
        if player not in flags or decision is None:
            raise UnsupportedSqueezeEvidence("missing_pre_action_facts")
        if kind in {"raises", "bets", "completes"}:
            if not opened:
                opened = True
                continue
            if called_open:
                legal = _can_raise(decision)
                flags[player] = SqueezeFlags(legal, legal)
            break
        if opened:
            if called_open:
                legal = _can_raise(decision)
                flags[player] = SqueezeFlags(flags[player].chance or legal, flags[player].done)
            called_open |= kind == "calls"
    return flags


def compare_squeeze_flags(
    hand: Any, stored: dict[str, SqueezeFlags], *, source_complete: bool = False
) -> tuple[str, dict[str, SqueezeFlags]]:
    """Compare identified rows after independent verification of the full source.

    A syntactically valid action prefix alone cannot establish completeness.
    The caller must verify the saved source and its player identities first.
    """
    if source_complete is not True:
        return "replay_required", {}
    if any(not isinstance(flags, SqueezeFlags) or not isinstance(flags.chance, bool)
           or not isinstance(flags.done, bool) or (flags.done and not flags.chance)
           for flags in stored.values()):
        return "reimport_required", {}
    try:
        derived = rederive_nlhe_squeeze(hand)
    except UnsupportedSqueezeEvidence:
        return "unsupported", {}
    if set(stored) != set(derived):
        return "reimport_required", {}
    changes = {player: flags for player, flags in derived.items() if stored[player] != flags}
    return ("repairable" if changes else "unchanged"), changes
