"""Resolve draw facts at a decision's strict action prefix.

Source events are authoritative when available. They are selected by player
and draw number, never by row position. Copies of an authoritative source
are reconciled only when their identity and typed attributes agree. Other
duplicates remain ambiguous.

Older callers may supply only the normalized DecisionContext projections.
Those projections promise that zero denotes an explicit stand-pat event and
that the round is known. Duplicate projections cannot prove event identity.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, TypeGuard

MAX_DRAW_BY_VARIANT = {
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
    "drawmaha": 5,
    "drawmadugi": 5,
    "drawmaha_high": 5,
    "drawmaha_captain": 5,
}


class EvidenceState(StrEnum):
    KNOWN = "known"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    INVALID = "invalid"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class DrawSource:
    site_hand_id: int | None
    database_hand_id: int | None
    variant: str | None
    action_no: int | None


@dataclass(frozen=True)
class DrawEvidence:
    state: EvidenceState
    count: int | None
    reason: str | None
    draw_number: int | None
    player: str | None
    source: DrawSource

    @property
    def source_action_no(self) -> int | None:
        return self.source.action_no


def _integer(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_round(value: object, variant: str | None) -> TypeGuard[int]:
    return _integer(value) and 1 <= value <= 3 and (variant not in {"27_1draw", "a5_1draw", "fivedraw"} or value == 1)


_Fact = tuple[EvidenceState, str | None, int | None, int | None]


def _unknown_fact(state: EvidenceState, reason: str) -> _Fact:
    return state, reason, None, None


def _source_precedes_decision(source: object, decision: object) -> bool:
    return _integer(source) and _integer(decision) and 0 < source < decision


def _future_source(event: Any, context: Any) -> bool:
    source = getattr(event, "source_action_no", None)
    decision = getattr(context, "action_no", None)
    return _integer(source) and _integer(decision) and decision >= 0 and source >= decision


def _source_fact(event: Any, context: Any) -> _Fact:
    source = getattr(event, "source_action_no", None)
    decision_action = getattr(context, "action_no", None)
    explicit_pat = getattr(event, "explicit_pat", None)
    count = getattr(event, "cards_drawn", None)
    reported = getattr(event, "reported_num_discarded", None)
    valid_source = _source_precedes_decision(source, decision_action)
    if not valid_source or not isinstance(explicit_pat, bool):
        return _unknown_fact(EvidenceState.INVALID, "draw_invalid")
    if explicit_pat:
        valid_report = reported is None or (_integer(reported) and reported == 0)
        valid_count = _integer(count) and count == 0 and valid_report
    else:
        valid_count = (count is None or (_integer(count) and count > 0)) and (
            reported is None or (_integer(reported) and reported == count)
        )
    if not valid_count:
        return _unknown_fact(EvidenceState.INVALID, "draw_invalid")
    return EvidenceState.KNOWN, None, count, source


def _read_sources(context: Any, player: str | None, round_no: int) -> _Fact:
    if not isinstance(player, str) or not player:
        return _unknown_fact(EvidenceState.UNKNOWN, "draw_missing")
    events = [
        event
        for event in (getattr(context, "draw_observations", ()) or ())
        if getattr(event, "player_id", None) == player and not _future_source(event, context)
    ]
    if not events:
        return _unknown_fact(EvidenceState.MISSING, "draw_missing")
    if any(not _integer(getattr(event, "draw_number", None)) for event in events):
        return _unknown_fact(EvidenceState.UNKNOWN, "draw_round_unknown_or_mismatched")
    matching: list[Any] = []
    reconciled = getattr(context, "draw_observations_authoritative", False) is True
    for event in events:
        if event.draw_number != round_no:
            continue
        if not reconciled or not any(_same_source_copy(event, prior) for prior in matching):
            matching.append(event)
    if len(matching) != 1:
        state, reason = (
            (EvidenceState.AMBIGUOUS, "draw_ambiguous")
            if matching
            else (EvidenceState.UNKNOWN, "draw_round_unknown_or_mismatched")
        )
        return _unknown_fact(state, reason)
    if _source_has_conflicting_identity(context, matching[0]):
        return _unknown_fact(EvidenceState.AMBIGUOUS, "draw_ambiguous")
    return _source_fact(matching[0], context)


def _same_source_copy(event: Any, prior: Any) -> bool:
    """Collapse copies of a proven source without equating booleans and integers."""
    source = getattr(event, "source_action_no", None)
    if not _integer(source) or source <= 0 or event != prior:
        return False
    fields = ("draw_number", "cards_drawn", "explicit_pat", "source_action_no", "reported_num_discarded")
    return all(type(getattr(event, field, None)) is type(getattr(prior, field, None)) for field in fields)


def _source_has_conflicting_identity(context: Any, event: Any) -> bool:
    """A normalized action number cannot identify two actors or draw rounds."""
    source = getattr(event, "source_action_no", None)
    if not _integer(source):
        return False
    player = getattr(event, "player_id", None)
    draw = getattr(event, "draw_number", None)
    return any(
        _integer(getattr(other, "source_action_no", None))
        and other.source_action_no == source
        and (
            getattr(other, "player_id", None) != player
            or not _integer(getattr(other, "draw_number", None))
            or other.draw_number != draw
        )
        for other in (getattr(context, "draw_observations", ()) or ())
    )


def _opponent_projection(context: Any, player: str | None) -> tuple[list[Any], list[Any]]:
    counts = [count for name, count in (getattr(context, "opponent_cards_drawn", ()) or ()) if name == player]
    rounds = [value for name, value in (getattr(context, "opponent_draw_rounds", ()) or ()) if name == player]
    return counts, rounds


def _read_projection(context: Any, player: str | None, round_no: int, *, hero: bool) -> _Fact:
    if hero:
        return EvidenceState.KNOWN, None, getattr(context, "cards_drawn", None), None
    counts, rounds = _opponent_projection(context, player)
    if len(counts) > 1 or len(rounds) > 1:
        return _unknown_fact(EvidenceState.AMBIGUOUS, "draw_ambiguous")
    if not counts:
        return _unknown_fact(EvidenceState.MISSING, "draw_missing")
    if len(rounds) != 1 or not _integer(rounds[0]) or rounds[0] != round_no:
        return _unknown_fact(EvidenceState.UNKNOWN, "draw_round_unknown_or_mismatched")
    return EvidenceState.KNOWN, None, counts[0], None


def _projection_issue(context: Any, player: str | None, round_no: int, count: int, *, hero: bool) -> _Fact | None:
    if hero:
        projected = getattr(context, "cards_drawn", None)
        if not _integer(projected) or projected != count:
            return _unknown_fact(EvidenceState.UNKNOWN, "draw_invalid")
        return None
    counts, rounds = _opponent_projection(context, player)
    if len(counts) > 1 or len(rounds) > 1:
        return _unknown_fact(EvidenceState.AMBIGUOUS, "draw_ambiguous")
    if counts and (not _integer(counts[0]) or counts[0] != count):
        return _unknown_fact(EvidenceState.UNKNOWN, "draw_invalid")
    if rounds and (not _integer(rounds[0]) or rounds[0] != round_no):
        return _unknown_fact(EvidenceState.UNKNOWN, "draw_round_unknown_or_mismatched")
    return None


def _validated_fact(context: Any, player: str | None, round_no: int, maximum: int, *, hero: bool) -> _Fact:
    # Select the evidence mode using only this player's decision prefix.
    # Future or unrelated observations cannot disable a valid projection.
    has_sources = getattr(context, "draw_observations_authoritative", False) or any(
        getattr(event, "player_id", None) == player and not _future_source(event, context)
        for event in (getattr(context, "draw_observations", ()) or ())
    )
    fact = (
        _read_sources(context, player, round_no)
        if has_sources
        else _read_projection(context, player, round_no, hero=hero)
    )
    state, _reason, count, _source = fact
    if state != EvidenceState.KNOWN:
        return fact
    if count is None:
        return _unknown_fact(EvidenceState.MISSING, "draw_missing")
    if not _integer(count) or not 0 <= count <= maximum:
        return _unknown_fact(EvidenceState.INVALID, "draw_invalid")
    issue = _projection_issue(context, player, round_no, count, hero=hero) if has_sources else None
    return issue or fact


def _resolve(context: Any, player: str | None, *, hero: bool) -> DrawEvidence:
    round_no = getattr(context, "draw_number", None)
    variant = getattr(context, "variant", None)
    hand_id = getattr(context, "hand_id", None)
    database_hand_id = getattr(context, "database_hand_id", None)

    def result(fact: _Fact) -> DrawEvidence:
        state, reason, count, source = fact
        origin = DrawSource(
            hand_id if _integer(hand_id) else None,
            database_hand_id if _integer(database_hand_id) else None,
            variant if isinstance(variant, str) else None,
            source,
        )
        return DrawEvidence(state, count, reason, round_no if _integer(round_no) else None, player, origin)

    maximum = MAX_DRAW_BY_VARIANT.get(variant) if isinstance(variant, str) else None
    if maximum is None:
        return result(_unknown_fact(EvidenceState.UNSUPPORTED, "draw_variant_unsupported"))
    if not _valid_round(round_no, variant):
        return result(_unknown_fact(EvidenceState.UNKNOWN, "draw_round_unknown_or_mismatched"))
    if not hero and (not player or tuple(getattr(context, "active_opponents", ()) or ()).count(player) != 1):
        return result(_unknown_fact(EvidenceState.UNKNOWN, "draw_player_not_active"))

    return result(_validated_fact(context, player, round_no, maximum, hero=hero))


def resolve_hero_draw(context: Any) -> DrawEvidence:
    """Resolve the decision player's draw from the strict prefix."""
    return _resolve(context, getattr(context, "player_id", None), hero=True)


def resolve_opponent_draw(context: Any, player: str | None) -> DrawEvidence:
    """Resolve one active opponent's draw at the decision's round."""
    return _resolve(context, player, hero=False)
