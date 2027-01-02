"""Validate explicitly observed OFC events against independently recorded rows.

This module never derives decisions or discards from final cards. A native
commit marker alone cannot establish a placement. Fantasy Land requires a
separate rule profile and is deliberately refused here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from fpdb_3_legacy.http_capture_ofc import OFC_ROW_LIMITS

_CARD = re.compile(r"[2-9TJQKA][cdhs]\Z")


@dataclass(frozen=True)
class OFCEvent:  # pylint: disable=too-many-instance-attributes
    index: int
    turn: int
    kind: str
    player: str | None
    source: str
    cards: tuple[str, ...] = ()
    slots: tuple[tuple[str, int, str], ...] = ()
    visibility: str = "private"
    confidence: str = "observed"


@dataclass(frozen=True)
class OFCEventVerdict:
    complete: bool
    last_verified_event: int | None
    errors: tuple[str, ...]


@dataclass
class _Turn:
    cards: tuple[str, ...]
    slots: dict[tuple[str, int], str] = field(default_factory=dict)
    discarded: list[str] = field(default_factory=list)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _valid_card(card: Any) -> bool:
    return isinstance(card, str) and _CARD.fullmatch(card) is not None


def _deal(event, pending, used, turn, variant) -> None:
    _require(event.visibility == "private", "deal must remain private")
    count = 5 if turn == 0 else 1 if variant == "classic" else 3
    _require(len(event.cards) == count and not event.slots, "invalid or missing deal")
    _require(all(_valid_card(card) for card in event.cards), "unknown dealt card")
    _require(len(set(event.cards)) == count and not used.intersection(event.cards), "duplicate dealt card")
    pending[event.player] = _Turn(event.cards)
    used.update(event.cards)


def _place(event, pending, boards) -> None:
    turn = pending[event.player]
    _require(bool(event.slots) and not event.cards, "placement has no observed slots")
    for row, index, card in event.slots:
        _require(row in OFC_ROW_LIMITS and (isinstance(index, int) and not isinstance(index, bool)) and 0 <= index < OFC_ROW_LIMITS[row], "invalid slot")
        _require(
            card in turn.cards and card not in turn.discarded and card not in turn.slots.values(), "invalid placed card"
        )
        _require((row, index) not in boards[event.player] and (row, index) not in turn.slots, "occupied slot")
        turn.slots[row, index] = card


def _discard(event, pending) -> None:
    turn = pending[event.player]
    _require(event.visibility == "private", "discard must remain private")
    _require(bool(event.cards) and not event.slots, "discard not observed")
    for card in event.cards:
        _require(
            card in turn.cards and card not in turn.slots.values() and card not in turn.discarded, "invalid discard"
        )
        turn.discarded.append(card)


def _commit(event, pending, boards, next_turn, variant) -> None:
    turn = pending[event.player]
    placed = 5 if event.turn == 0 else 1 if variant == "classic" else 2
    discarded = 0 if event.turn == 0 or variant == "classic" else 1
    _require(not event.cards and not event.slots, "commit carries unverified cards")
    _require(len(turn.slots) == placed and len(turn.discarded) == discarded, "incomplete turn")
    _require(set(turn.slots.values()).union(turn.discarded) == set(turn.cards), "unaccounted dealt card")
    boards[event.player].update(turn.slots)
    del pending[event.player]
    next_turn[event.player] += 1


def _settle(event, pending, boards, next_turn, final, turns) -> None:
    _require(event.player is None and not event.cards and not event.slots, "invalid settlement")
    _require(
        (isinstance(event.turn, int) and not isinstance(event.turn, bool)) and event.turn == turns and not pending and all(n == turns for n in next_turn.values()),
        "incomplete hand",
    )
    for player, board in boards.items():
        for row, limit in OFC_ROW_LIMITS.items():
            cards = final[player].get(row, [])
            _require(len(cards) == limit, "incomplete final oracle")
            _require(all(board.get((row, i)) == card for i, card in enumerate(cards)), "final rows differ")


def _apply_event(event, pending, boards, next_turn, used, final, turns, variant) -> bool:
    if event.kind == "settlement":
        _settle(event, pending, boards, next_turn, final, turns)
        return True
    _require(event.player in boards, "unknown player")
    _require((isinstance(event.turn, int) and not isinstance(event.turn, bool)) and event.turn == next_turn[event.player] < turns, "turn gap or repeat")
    if event.kind == "deal":
        _require(event.player not in pending, "duplicate deal")
        _require(event.turn == min(next_turn.values()), "previous turn incomplete")
        _deal(event, pending, used, event.turn, variant)
    else:
        _require(event.player in pending, "missing deal")
        if event.kind == "place":
            _place(event, pending, boards)
        elif event.kind == "discard":
            _discard(event, pending)
        elif event.kind == "commit":
            _commit(event, pending, boards, next_turn, variant)
        else:
            raise ValueError("unknown event")
    return False


def verify_ofc_events(events: list[OFCEvent], final: dict, *, variant: str) -> OFCEventVerdict:
    """Check a contiguous observed prefix and compare a terminal settlement.

    Repeated identical records at the same index are ignored. Different
    records at that index, gaps and unproven actions stop verification.
    """
    if variant not in {"pineapple", "pineapple_27", "classic"}:
        return OFCEventVerdict(False, None, ("unsupported ruleset",))
    if len(final) not in (2, 3):
        return OFCEventVerdict(False, None, ("invalid player count",))
    turns = 9 if variant == "classic" else 5
    boards = {player: {} for player in final}
    next_turn = {player: 0 for player in final}
    pending: dict[str, _Turn] = {}
    used: set[str] = set()
    seen: dict[int, OFCEvent] = {}
    last = None
    settled = False
    for event in events:
        try:
            if event.index in seen:
                _require(seen[event.index] == event, "conflicting event index")
                continue
            _require((isinstance(event.index, int) and not isinstance(event.index, bool)) and event.index == len(seen), "event index gap")
            _require(not settled, "event after settlement")
            _require(bool(event.source) and event.confidence == "observed", "unproven event")
            _require(event.visibility in {"private", "public", "reveal"}, "invalid visibility")
            settled = _apply_event(event, pending, boards, next_turn, used, final, turns, variant)
            seen[event.index] = event
            last = event.index
        except (ValueError, KeyError, TypeError) as exc:
            return OFCEventVerdict(False, last, (str(exc),))
    return OFCEventVerdict(settled, last, () if settled else ("missing settlement",))


def observed_ofc_rounds(events: list[OFCEvent], final: dict, *, variant: str) -> tuple[list[dict], OFCEventVerdict]:
    """Project only validated commits into the existing OFC round format.

    The full event stream remains the authority for event-level navigation.
    Incomplete turns and events after the first gap are never projected.
    """
    verdict = verify_ofc_events(events, final, variant=variant)
    rounds: list[dict] = []
    pending: dict[str, dict] = {}
    seen: set[int] = set()
    for event in events:
        if verdict.last_verified_event is None or event.index > verdict.last_verified_event:
            break
        if event.index in seen:
            continue
        seen.add(event.index)
        if event.kind == "deal":
            pending[event.player] = {"dealt": list(event.cards), "placed_slots": {}, "discarded": []}
        elif event.kind == "place":
            if event.visibility == "private":
                pending[event.player]["private_placement"] = True
            for row, index, card in event.slots:
                pending[event.player]["placed_slots"].setdefault(row, []).append({"index": index, "card": card})
        elif event.kind == "discard":
            pending[event.player]["discarded"].extend(event.cards)
        elif event.kind == "commit":
            turn = pending.pop(event.player)
            rounds.append(
                {
                    **turn,
                    "round": event.turn + 1,
                    "player": event.player,
                    "event_index": event.index,
                    "source": event.source,
                    "discard_verified": True,
                }
            )
    return rounds, verdict
