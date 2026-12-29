"""Read-only reconstruction of opener and cold four-bet attribution in NLHE."""

from dataclasses import dataclass
from typing import Any

from fpdb_3_legacy.raise_eligibility import _decision_source_context, hand_decision_timeline


class UnsupportedFourBetEvidence(ValueError):
    """The saved source does not establish a four-bet decision."""


@dataclass(frozen=True)
class FourBetFlags:
    chance: bool
    done: bool


@dataclass(frozen=True)
class FourBetAttribution:
    opener: dict[str, FourBetFlags]
    cold: dict[str, FourBetFlags]


def _verified_source(hand: Any):
    game = getattr(hand, "gametype", None)
    if not isinstance(game, dict) or (game.get("base"), game.get("category"), game.get("limitType")) != (
        "hold", "holdem", "nl"
    ):
        raise UnsupportedFourBetEvidence("unsupported_betting_structure")
    timeline = hand_decision_timeline(hand)
    if timeline.decisions is None:
        raise UnsupportedFourBetEvidence(timeline.unsupported_reason or "invalid_hand_state")
    source = _decision_source_context(hand)
    if (timeline.participation_provenance != "source_seats" or source is None
            or len(source[3]) != len(getattr(hand, "_source_seats", ()))):
        raise UnsupportedFourBetEvidence("unverified_source_seats")
    players = [player[1] for player in hand.players]
    if len(set(players)) != len(players):
        raise UnsupportedFourBetEvidence("duplicate_player")
    return timeline, players


def rederive_nlhe_four_bets(hand: Any) -> FourBetAttribution:
    """Classify the next raise after an open and a three-bet by actor identity.

    The opener's flags and cold four-bet flags are separate. No historical
    rows are read or written. The caller must independently verify completeness
    before using these results in a historical comparison.
    """
    timeline, players = _verified_source(hand)
    opener = None
    raise_count = 0
    opener_flags = {player: FourBetFlags(False, False) for player in players}
    cold_flags = dict(opener_flags)
    street = hand.actionStreets[1]
    for index, action in enumerate(hand.actions.get(street, ())):
        player, kind = action[:2]
        decision = timeline.decisions.get((street, index))
        if player not in opener_flags or decision is None:
            raise UnsupportedFourBetEvidence("missing_pre_action_facts")
        aggressive = kind in {"raises", "bets", "completes"}
        if raise_count == 2:
            if decision.can_raise is None:
                raise UnsupportedFourBetEvidence("unknown_reopening_policy")
            legal = decision.can_raise and decision.remaining_stack > decision.to_call and bool(decision.responders)
            flags = opener_flags if player == opener else cold_flags
            previous = flags[player]
            flags[player] = FourBetFlags(previous.chance or legal, previous.done or (legal and aggressive))
            if aggressive:
                break
        if aggressive:
            if raise_count == 0:
                opener = player
            raise_count += 1
    return FourBetAttribution(opener_flags, cold_flags)


def compare_opener_four_bets(
    hand: Any, stored: dict[str, FourBetFlags], *, source_complete: bool = False
) -> tuple[str, dict[str, FourBetFlags]]:
    """Compare opener rows only after independent source verification."""
    if source_complete is not True:
        return "replay_required", {}
    if any(not isinstance(flags, FourBetFlags) or not isinstance(flags.chance, bool)
           or not isinstance(flags.done, bool) or (flags.done and not flags.chance)
           for flags in stored.values()):
        return "reimport_required", {}
    try:
        derived = rederive_nlhe_four_bets(hand).opener
    except UnsupportedFourBetEvidence:
        return "unsupported", {}
    if set(stored) != set(derived):
        return "reimport_required", {}
    changes = {player: flags for player, flags in derived.items() if stored[player] != flags}
    return ("repairable" if changes else "unchanged"), changes
