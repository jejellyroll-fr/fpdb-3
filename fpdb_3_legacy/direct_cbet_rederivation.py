"""Read-only NLHE direct continuation-bet response reconstruction."""

from dataclasses import dataclass
from typing import Any

from fpdb_3_legacy.raise_eligibility import _decision_source_context


class UnsupportedCbetEvidence(ValueError):
    """The source cannot establish direct C-bet responses."""


@dataclass(frozen=True)
class DirectCbetFlags:
    chance: bool = False
    folded: bool = False
    response: str = "N"


@dataclass(frozen=True)
class DirectCbetDecision:
    """A response linked to the original wager in the street action list."""

    street: int
    player: str
    wager_index: int
    response_index: int
    response: str


_RESPONSES = {"folds": "F", "calls": "C", "raises": "R", "bets": "R"}
_WAGERS = {"raises", "bets"}
_ACTIONS = set(_RESPONSES) | {"checks"}


def _street_facts(actions, initiative, street):
    """Return direct responses and the initiative carried to the next street."""
    first_wager = next((i for i, action in enumerate(actions) if action[1] in _WAGERS), None)
    last_raise = next((action[0] for action in reversed(actions) if action[1] == "raises"), None)
    first_actor = actions[first_wager][0] if first_wager is not None else None
    next_initiative = last_raise or (first_actor if first_actor == initiative else None)
    if first_wager is None or first_actor != initiative:
        return (), next_initiative

    responses = []
    seen = {first_actor}
    for index in range(first_wager + 1, len(actions)):
        player, kind = actions[index][:2]
        if kind in _RESPONSES and player not in seen:
            responses.append(DirectCbetDecision(street, player, first_wager, index, _RESPONSES[kind]))
            seen.add(player)
        if kind in _WAGERS:
            break
    return tuple(responses), next_initiative


def direct_cbet_decisions(hand: Any) -> tuple[DirectCbetDecision, ...]:
    """Reconstruct direct response decisions with their street action indices.

    A raise changes the wager faced by subsequent players. Delayed bets after
    a checked-through street are outside this direct continuation chain.
    Historical source completeness must be verified by the caller.
    """
    game = getattr(hand, "gametype", None)
    if not isinstance(game, dict) or (game.get("base"), game.get("category"), game.get("limitType")) != (
        "hold", "holdem", "nl"
    ):
        raise UnsupportedCbetEvidence("unsupported_betting_structure")
    seats = getattr(hand, "_source_seats", ())
    source = _decision_source_context(hand)
    if not seats or source is None or len(source[3]) != len(seats):
        raise UnsupportedCbetEvidence("unverified_source_seats")
    players = [player[1] for player in hand.players]
    if len(set(players)) != len(players):
        raise UnsupportedCbetEvidence("duplicate_player")
    actions_by_street = getattr(hand, "actions", None)
    if not isinstance(actions_by_street, dict):
        raise UnsupportedCbetEvidence("missing_actions")
    for street_name in ("PREFLOP", "FLOP", "TURN", "RIVER"):
        for action in actions_by_street.get(street_name, ()):
            if len(action) < 2 or action[0] not in players or action[1] not in _ACTIONS:
                raise UnsupportedCbetEvidence("unsupported_action")
    preflop = actions_by_street.get("PREFLOP", ())
    initiative = next((action[0] for action in reversed(preflop) if action[1] == "raises"), None)
    decisions = []
    for street, name in enumerate(("FLOP", "TURN", "RIVER"), 1):
        responses, initiative = _street_facts(actions_by_street.get(name, ()), initiative, street)
        decisions.extend(responses)
    return tuple(decisions)


def rederive_nlhe_direct_cbets(hand: Any) -> dict[tuple[int, str], DirectCbetFlags]:
    """Project direct response decisions to the persisted player fields."""
    decisions = direct_cbet_decisions(hand)
    result = {(street, player[1]): DirectCbetFlags() for street in (1, 2, 3) for player in hand.players}
    for decision in decisions:
        result[decision.street, decision.player] = DirectCbetFlags(
            True, decision.response == "F", decision.response
        )
    return result


def compare_direct_cbets(hand: Any, stored: dict[tuple[int, str], DirectCbetFlags], *, source_complete: bool = False):
    """Compare complete identified rows after independent source verification."""
    if source_complete is not True:
        return "replay_required", {}
    if any(not isinstance(flags, DirectCbetFlags) or not isinstance(flags.chance, bool)
           or not isinstance(flags.folded, bool) or flags.response not in ("N", "F", "C", "R")
           or flags.chance != (flags.response != "N") or flags.folded != (flags.response == "F")
           for flags in stored.values()):
        return "reimport_required", {}
    try:
        derived = rederive_nlhe_direct_cbets(hand)
    except UnsupportedCbetEvidence:
        return "unsupported", {}
    if set(stored) != set(derived):
        return "reimport_required", {}
    changes = {key: flags for key, flags in derived.items() if stored[key] != flags}
    return ("repairable" if changes else "unchanged"), changes
