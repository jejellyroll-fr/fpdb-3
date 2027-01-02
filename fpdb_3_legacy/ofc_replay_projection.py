"""Point-in-time OFC views for offline replay. No Qt or database dependencies.

The default viewer is a spectator. Private evidence is visible only to its
owner. A snapshot delta is an observation, not proof of an intervening turn.
"""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from fpdb_3_legacy.http_capture_ofc import OFC_ROW_LIMITS, OFCHand
from fpdb_3_legacy.ofc_cards import canonical_card

_CARD = re.compile(r"[2-9TJQKA][cdhs]\Z")


@dataclass
class OFCReplayState:  # pylint: disable=too-many-instance-attributes
    round_index: int
    phase: str
    rounds: list[dict[str, Any]]
    current_round: dict[str, Any] | None
    visible_rows: dict[str, dict[str, list[str]]]
    actor: str | None = None
    pending_cards: list[str] = field(default_factory=list)
    placed_cards: list[str] = field(default_factory=list)
    discarded_cards: list[str] = field(default_factory=list)
    private_pending: bool = True
    turn_number: int | None = None
    scores: dict[str, Decimal] = field(default_factory=dict)
    payouts: dict[str, Decimal] = field(default_factory=dict)
    session_totals: dict[str, Decimal] = field(default_factory=dict)
    source_event_index: int | None = None
    unassigned_rows: list[list[str]] = field(default_factory=list)
    unassigned_roles: list[str | None] = field(default_factory=list)


def _empty_board() -> dict[str, list[str]]:
    return {row: ["--"] * limit for row, limit in OFC_ROW_LIMITS.items()}


def _copy_boards(boards: dict[str, dict[str, list[str]]]) -> dict[str, dict[str, list[str]]]:
    return {name: {row: list(cards) for row, cards in board.items()} for name, board in boards.items()}


def _card(value: Any) -> bool:
    return isinstance(value, str) and _CARD.fullmatch(canonical_card(value)) is not None


def _apply_placements(board: dict[str, list[str]], event: dict[str, Any]) -> dict[str, list[str]]:
    """Apply only valid, distinct cards in known rows and slots."""
    additions: dict[str, list[str]] = {}
    seen = {card for cards in board.values() for card in cards if _card(card)}
    slots = event.get("placed_slots") or {}
    placed = event.get("placed") or {}
    for row, limit in OFC_ROW_LIMITS.items():
        candidates = []
        if slots:
            for slot in slots.get(row, []):
                if isinstance(slot, dict):
                    candidates.append((slot.get("index"), slot.get("card")))
        else:
            for card in placed.get(row, []):
                candidates.append((None, card))
        for index, card in candidates:
            card = canonical_card(card) if isinstance(card, str) else card
            if not _card(card) or card in seen:
                continue
            if index is None and not slots:
                index = next((i for i, value in enumerate(board[row]) if value == "--"), None)
            if (not isinstance(index, int) or isinstance(index, bool)) or not 0 <= index < limit or board[row][index] != "--":
                continue
            board[row][index] = card
            seen.add(card)
            additions.setdefault(row, []).append(card)
    return additions


def _visible_deal(cards: list[Any], actor: str, viewer: str | None, public: bool) -> tuple[list[str], bool]:
    visible = viewer is not None and actor == viewer or public
    return ([canonical_card(card) if visible and _card(card) else "0" for card in cards], not visible)


def _append_deal(states, timeline, boards, index, event, actor, number, viewer) -> None:
    dealt = event.get("dealt") or event.get("active") or []
    if not isinstance(dealt, (list, tuple)):
        return
    pending, private = _visible_deal(list(dealt), actor, viewer, event.get("deal_visibility") == "public")
    if not pending:
        return
    label = {"round": number, "player": actor}
    states.append(
        OFCReplayState(
            index,
            "deal",
            deepcopy(timeline) + [dict(label)],
            label,
            _copy_boards(boards),
            actor=actor,
            pending_cards=pending,
            private_pending=private,
            turn_number=number,
        )
    )


def _final_boards(hand, boards) -> None:
    for player in hand.players:
        board = boards[player.name]
        for row, limit in OFC_ROW_LIMITS.items():
            final = getattr(player, row, []) or []
            if any(_card(card) for card in final):
                board[row] = ([canonical_card(card) if _card(card) else "--" for card in final] + ["--"] * limit)[
                    :limit
                ]


def ofc_replay_mode(hand: OFCHand) -> str:
    """Describe the strongest supported view without certifying inferred turns."""
    if hand.validation.get("verified_timeline") is True and project_saved_ofc_events(hand):
        return "verified_chronology"
    if hand.rounds or project_saved_ofc_events(hand, allow_partial=True):
        return "partial_chronology"
    if any(_card(card) for player in hand.players for row in OFC_ROW_LIMITS for card in getattr(player, row, []) or []):
        return "verified_rows"
    return "scores_only"


def _result_values(hand):
    scores = {p.name: p.points for p in hand.players if p.points is not None}
    for name, value in (hand.result.get("points_settled") or {}).items():
        if value is not None:
            scores[name] = Decimal(str(value))
    payouts = {p.name: p.collected for p in hand.players if p.collected is not None}
    for item in hand.result.get("payouts") or []:
        if not isinstance(item, dict) or not item.get("player"):
            continue
        scale, amount = item.get("native_units_per_display_unit"), item.get("amount_native")
        if (isinstance(scale, int) and not isinstance(scale, bool)) and scale > 0 and (isinstance(amount, int) and not isinstance(amount, bool)):
            payouts[item["player"]] = Decimal(amount) / scale
        elif item.get("amount_displayed") is not None:
            try:
                value = Decimal(str(item["amount_displayed"]))
            except InvalidOperation:
                continue
            if value.is_finite():
                payouts[item["player"]] = value
    return scores, payouts


def _session_totals(hand):
    """Return only explicitly captured cumulative scores."""
    totals = hand.result.get("total_scores") or {}
    if not isinstance(totals, dict):
        return {}
    result = {}
    for name, value in totals.items():
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError):
            continue
        if number.is_finite():
            result[name] = number
    return result


def build_ofc_states(hand: OFCHand, *, viewer: str | None = None) -> list[OFCReplayState]:
    """Build independent views in observed order, with results visible only at settlement.

    A viewer of None means spectator. Unknown source fields are deliberately
    omitted from the timeline. Round numbers are source turn labels, while
    round_index is the zero-based source event position.
    """
    boards = {player.name: _empty_board() for player in hand.players}
    hidden: dict[str, dict[str, list[str]]] = {}
    timeline: list[dict[str, Any]] = []
    states: list[OFCReplayState] = []

    for index, event in enumerate(hand.rounds):
        if not isinstance(event, dict):
            continue
        actor = event.get("player")
        if not isinstance(actor, str) or actor not in boards:
            continue
        number = event.get("round")
        number = number if (isinstance(number, int) and not isinstance(number, bool)) else None
        label = {"round": number, "player": actor}
        _append_deal(states, timeline, boards, index, event, actor, number, viewer)

        # Fantasy Land stays private until a source explicitly reveals it.
        private_rows = bool(event.get("fantasy_land") or event.get("private_placement"))
        visible = not private_rows or actor == viewer
        target = boards[actor] if visible else hidden.setdefault(actor, _empty_board())
        additions = _apply_placements(target, event)
        if additions:
            shown = additions if visible else {}
            entry = {**label, "placed": {row: list(cards) for row, cards in shown.items()}}
            timeline.append(entry)
            discarded = []
            if actor == viewer and event.get("discard_verified") is True:
                discarded = [card for card in event.get("discarded", []) if _card(card)]
            states.append(
                OFCReplayState(
                    index,
                    "place",
                    [
                        {**item, "placed": {row: list(cards) for row, cards in item["placed"].items()}}
                        for item in timeline
                    ],
                    {**label, "placed": {row: list(cards) for row, cards in shown.items()}},
                    _copy_boards(boards),
                    actor=actor,
                    placed_cards=[card for cards in shown.values() for card in cards],
                    discarded_cards=discarded,
                    turn_number=number,
                )
            )

    scores, payouts = _result_values(hand)
    totals = _session_totals(hand)
    has_result = bool(scores or payouts or totals or hand.result.get("unassigned_rows")) or any(
        p.points is not None or any(getattr(p, row, []) for row in OFC_ROW_LIMITS) for p in hand.players
    )
    if not has_result:
        states.append(OFCReplayState(len(hand.rounds), "partial", deepcopy(timeline), None, _copy_boards(boards)))
        return states

    # Final rows belong only to players whose ownership has been established.
    # Unassigned rows are never attached to a seat.
    _final_boards(hand, boards)
    unassigned = [
        row
        for row in hand.result.get("unassigned_rows", [])
        if isinstance(row, dict) and 1 <= len(row.get("cards", [])) <= 5
    ]
    states.append(
        OFCReplayState(
            len(hand.rounds),
            "result",
            [{**item, "placed": {row: list(cards) for row, cards in item["placed"].items()}} for item in timeline],
            None,
            _copy_boards(boards),
            scores=scores,
            payouts=payouts,
            session_totals=totals,
            unassigned_rows=[[canonical_card(c) for c in row.get("cards", []) if _card(c)] for row in unassigned],
            unassigned_roles=[row.get("row") if row.get("row") in OFC_ROW_LIMITS else None for row in unassigned],
        )
    )
    return states


def build_ofc_event_states(hand: OFCHand, events, final: dict, *, variant: str, viewer: str | None = None):
    """Project an explicitly observed, validated event prefix without inventing steps.

    An incomplete stream has no settlement frame. The verdict accompanies the
    states so callers can distinguish a partial prefix from a complete hand.
    """
    from fpdb_3_legacy.ofc_event_stream import verify_ofc_events

    if {player.name for player in hand.players} != set(final):
        raise ValueError("OFC event players do not match the final oracle")
    verdict = verify_ofc_events(events, final, variant=variant)
    boards = {player.name: _empty_board() for player in hand.players}
    states = []
    timeline = []
    seen = set()
    for event in events:
        if verdict.last_verified_event is None or event.index > verdict.last_verified_event:
            break
        if event.index in seen:
            continue
        seen.add(event.index)
        actor = event.player
        visible = event.visibility in {"public", "reveal"} or actor == viewer and viewer is not None
        label = {"round": event.turn + 1, "player": actor, "kind": event.kind}
        pending = []
        placed = []
        discarded = []
        private = True
        if event.kind == "deal":
            pending, private = _visible_deal(list(event.cards), actor, viewer, event.visibility in {"public", "reveal"})
        elif event.kind == "place" and visible and actor in boards:
            shown = {}
            for row, index, card in event.slots:
                boards[actor][row][index] = card
                shown.setdefault(row, []).append(card)
                placed.append(card)
            label["placed"] = shown
        elif event.kind == "discard" and visible:
            discarded = list(event.cards)
        elif event.kind == "settlement":
            boards = {name: {row: list(cards) for row, cards in rows.items()} for name, rows in final.items()}
        timeline.append(label)
        scores, payouts = _result_values(hand) if event.kind == "settlement" else ({}, {})
        states.append(
            OFCReplayState(
                len(states),
                "result" if event.kind == "settlement" else event.kind,
                deepcopy(timeline),
                deepcopy(label) if event.kind != "settlement" else None,
                _copy_boards(boards),
                actor=actor,
                pending_cards=pending,
                placed_cards=placed,
                discarded_cards=discarded,
                private_pending=private,
                turn_number=event.turn + 1,
                scores=scores,
                payouts=payouts,
                session_totals=_session_totals(hand) if event.kind == "settlement" else {},
                source_event_index=event.index,
            )
        )
    return states, verdict


def project_saved_ofc_events(hand, *, viewer=None, allow_partial=False):
    """Project validated events, optionally returning only the proven prefix."""
    if not hand.result.get("ofc_events") or not allow_partial and hand.validation.get("verified_timeline") is not True:
        return None
    from fpdb_3_legacy.ofc_event_stream import OFCEvent

    try:
        events = [
            OFCEvent(
                **{
                    **event,
                    "cards": tuple(event.get("cards", ())),
                    "slots": tuple(tuple(slot) for slot in event.get("slots", ())),
                }
            )
            for event in hand.result["ofc_events"]
        ]
        final = {p.name: {row: getattr(p, row) for row in OFC_ROW_LIMITS} for p in hand.players}
        variant = hand.result.get("ofc_event_variant") or hand.variant.get("variant")
        variant = {"ofcp": "pineapple", "ofcp_27": "pineapple_27"}.get(variant, variant)
        states, verdict = build_ofc_event_states(hand, events, final, variant=variant, viewer=viewer)
        if verdict.complete and hand.validation.get("verified_timeline") is True:
            return states
        if allow_partial:
            return [state for state in states if state.phase != "result"] or None
        return None
    except (TypeError, ValueError, KeyError):
        return None
