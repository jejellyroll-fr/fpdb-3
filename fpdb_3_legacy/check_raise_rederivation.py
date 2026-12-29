"""Read-only reconstruction of NLHE Check-Raise V2 from first responses."""

from dataclasses import dataclass
from typing import Any

from fpdb_3_legacy.raise_eligibility import _decision_source_context, _normalize_hand_action, hand_decision_timeline


class UnsupportedCheckRaiseEvidence(ValueError):
    """The source does not establish a legal first check-raise response."""


@dataclass(frozen=True)
class CheckRaiseFlags:
    chance: bool
    done: bool


def _first_response(actions, player):
    """Find the first response to the opening wager following this player's check."""
    player_actions = [i for i, action in enumerate(actions) if action[0] == player]
    if not player_actions or actions[player_actions[0]][1] != "checks":
        return None
    wager_seen = False
    for index in range(player_actions[0] + 1, len(actions)):
        actor, kind = actions[index][:2]
        if actor == player and wager_seen and kind in {"calls", "folds", "raises"}:
            return index
        if kind in {"bets", "raises", "completes"}:
            if wager_seen:
                return None
            wager_seen = True
    return None


def _verified_timeline(hand: Any):
    game = getattr(hand, "gametype", None)
    if not isinstance(game, dict) or (game.get("base"), game.get("category"), game.get("limitType")) != (
        "hold", "holdem", "nl"
    ):
        raise UnsupportedCheckRaiseEvidence("unsupported_betting_structure")
    source = _decision_source_context(hand)
    if source is None or len(source[3]) != len(getattr(hand, "_source_seats", ())):
        raise UnsupportedCheckRaiseEvidence("unverified_source_seats")
    timeline = hand_decision_timeline(hand)
    if timeline.decisions is None:
        raise UnsupportedCheckRaiseEvidence(timeline.unsupported_reason or "invalid_hand_state")
    return timeline


def _response_flags(actions, index, decision):
    if decision is None or decision.can_raise is None or decision.to_call <= 0:
        raise UnsupportedCheckRaiseEvidence("unknown_raise_rights")
    raised = actions[index][1] == "raises"
    if raised:
        action = _normalize_hand_action(actions[index])
        if action is None:
            raise UnsupportedCheckRaiseEvidence("invalid_raise")
        total = action.total_to if action.total_to is not None else decision.street_commitment + action.amount_added
        if decision.permits_raise_to(total) is not True:
            raise UnsupportedCheckRaiseEvidence("contradictory_raise")
    return decision.can_raise, decision.can_raise and raised


def rederive_nlhe_check_raise_v2(hand: Any) -> dict[str, dict[str, bool]]:
    """Return V2 player fields without using stored statistical flags.

    A second wager or a later back-raise cannot replace the first response.
    Unknown rights and contradictory raises require further source review.
    """
    timeline = _verified_timeline(hand)
    players = [player[1] for player in hand.players]
    if len(set(players)) != len(players):
        raise UnsupportedCheckRaiseEvidence("duplicate_player")
    result = {
        player: {f"street{street}CheckRaise{kind}V2": False
                 for street in (1, 2, 3, 4) for kind in ("Chance", "Done")}
        for player in players
    }
    for street, name in enumerate(("FLOP", "TURN", "RIVER"), 1):
        actions = hand.actions.get(name, ())
        for player in players:
            index = _first_response(actions, player)
            if index is None:
                continue
            decision = timeline.decisions.get((name, index))
            chance, done = _response_flags(actions, index, decision)
            result[player][f"street{street}CheckRaiseChanceV2"] = chance
            result[player][f"street{street}CheckRaiseDoneV2"] = done
    return result
