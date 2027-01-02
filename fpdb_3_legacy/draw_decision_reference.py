"""Exact persisted identities for Draw Research navigation.

Research's street_action_index is zero-based. HandsActions.streetActionNo
and ReplayContexts.next_action.street_action_no are one-based.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

# HandsActions.actionId, as restored by Hand.select.
_ACTION_IDS = {"calls": 6, "raises": 7, "bets": 8, "stands pat": 9, "folds": 10, "checks": 11, "discards": 12}
_TRANSITION_ACTIONS = {"break_pat": "stands pat", "call_then_pat": "calls"}


def _integer(value: Any, minimum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _same(left: Any, right: Any) -> bool:
    if isinstance(left, (tuple, list)) and isinstance(right, (tuple, list)):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right, strict=True))
    return isinstance(left, right.__class__) and isinstance(right, left.__class__) and left == right


@dataclass(frozen=True)
class DrawDecisionReference:  # pylint: disable=too-many-instance-attributes
    # The immutable record carries the independent identity fields of all four consumers.
    database_hand_id: int
    site_name: str
    site_hand_id: int | str
    variant: str
    player_id: str
    draw_number: int
    street: int
    street_action_index: int
    action_no: int
    action_type: str
    source_identity: tuple[Any, ...]
    transition_kind: str | None = None
    opponent_id: str | None = None

    @property
    def decision_id(self) -> tuple[int, str, int, int, int]:
        return (self.database_hand_id, self.player_id, self.street, self.street_action_index, self.action_no)

    def valid(self) -> bool:
        source = self.source_identity
        return (
            _integer(self.database_hand_id, 1)
            and isinstance(self.site_name, str)
            and bool(self.site_name)
            and (_integer(self.site_hand_id, 1) or isinstance(self.site_hand_id, str) and bool(self.site_hand_id))
            and isinstance(self.variant, str)
            and bool(self.variant)
            and isinstance(self.player_id, str)
            and bool(self.player_id)
            and _integer(self.draw_number, 1)
            and _integer(self.street, 0)
            and _integer(self.street_action_index, 0)
            and _integer(self.action_no, 1)
            and isinstance(self.action_type, str)
            and self.action_type in _ACTION_IDS
            and (self.transition_kind is None or _TRANSITION_ACTIONS.get(self.transition_kind) == self.action_type)
            and (
                self.opponent_id is None
                or isinstance(self.opponent_id, str)
                and bool(self.opponent_id)
                and self.opponent_id != self.player_id
            )
            and isinstance(source, tuple)
            and len(source) == 10
            and _same(source[:4], (self.action_no, self.street_action_index + 1, self.street, self.player_id))
            and _integer(source[4], 1)
            and _same(source[5], _ACTION_IDS[self.action_type])
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def persisted_identities(hand: Any) -> dict[int, tuple[Any, ...]]:
    """Index unique stored actions once. Duplicate numbers remain unavailable."""
    identities: dict[int, tuple[Any, ...]] = {}
    duplicates: set[int] = set()
    for row in getattr(hand, "_persisted_action_identities", None) or ():
        if len(row) != 10 or not _integer(row[0], 1):
            continue
        number = row[0]
        if number in identities:
            duplicates.add(number)
        else:
            identities[number] = tuple(row)
    return {number: row for number, row in identities.items() if number not in duplicates}


def persisted_identity(hand: Any, action_no: Any) -> tuple[Any, ...] | None:
    """Return a unique stored action, without accepting bools as action numbers."""
    return persisted_identities(hand).get(action_no) if _integer(action_no, 1) else None


def make_draw_reference(
    *,
    database_hand_id: Any,
    site_name: Any,
    site_hand_id: Any,
    variant: Any,
    player_id: Any,
    draw_number: Any,
    street: Any,
    street_action_index: Any,
    action_no: Any,
    action_type: Any,
    source_identity: Any,
    transition_kind: str | None = None,
    opponent_id: str | None = None,
) -> DrawDecisionReference | None:
    if not isinstance(source_identity, tuple):
        return None
    ref = DrawDecisionReference(
        database_hand_id,
        site_name,
        site_hand_id,
        variant,
        player_id,
        draw_number,
        street,
        street_action_index,
        action_no,
        action_type,
        source_identity,
        transition_kind,
        opponent_id,
    )
    return ref if ref.valid() else None


def _read_reference(payload: Any) -> DrawDecisionReference | None:
    if not isinstance(payload, Mapping):
        return None
    try:
        values = dict(payload)
        if not isinstance(values.get("source_identity"), (tuple, list)):
            return None
        values["source_identity"] = tuple(values["source_identity"])
        ref = DrawDecisionReference(**values)
        return ref if ref.valid() else None
    except (TypeError, ValueError, KeyError):
        return None


def reference_from_row(row: Mapping[str, Any], *, surface: str) -> DrawDecisionReference | None:
    """Check all redundant public keys before accepting a report row."""
    ref = _read_reference(row.get("draw_reference"))
    if ref is None:
        return None
    return ref if _row_matches_reference(row, ref, surface) else None


def _row_matches_reference(row: Mapping[str, Any], ref: DrawDecisionReference, surface: str) -> bool:
    key: tuple[Any, ...]
    expected = {
        "database_hand_id": ref.database_hand_id,
        "player_id": ref.player_id,
        "draw_number": ref.draw_number,
        "hand_id": ref.site_hand_id,
    }
    for field in ("site_hand_id", "site_name", "variant", "action_no", "action_type", "street"):
        if field in row:
            expected[field] = getattr(ref, field)
    if surface == "matrix":
        if ref.opponent_id is None:
            return False
        expected["opponent_id"] = ref.opponent_id
        key = (*ref.decision_id, ref.draw_number)
    elif surface == "transition":
        if ref.transition_kind is None:
            return False
        expected["transition_kind"] = ref.transition_kind
        key = (ref.database_hand_id, ref.player_id, ref.draw_number, ref.action_no)
    elif surface == "ledger":
        if ref.transition_kind is not None or ref.opponent_id is not None:
            return False
        expected["street"] = ref.street
        key = ref.decision_id
    else:
        return False
    return all(key_name in row and _same(row[key_name], value) for key_name, value in expected.items()) and _same(
        row.get("decision_id"), key
    )


def prepared_draw_stats(hand: Any) -> Any:
    """Prepare the same in-memory statistics for Research and transition validation."""
    stats = getattr(hand, "stats", None)
    if stats is not None:
        for player in getattr(hand, "players", ()):
            if len(player) > 4 and (player[4] is None or str(player[4]).lower() == "none"):
                player[4] = "0"
        stats.getStats(hand)
    return stats


def transition_inputs(hand: Any, players: Any, actions: Any, *, situations: Any = None) -> tuple[Any, Any]:
    from .draw_transitions import DrawTransitionEvent
    from .player_situations import enumerate_situations

    draws = {"DRAWONE": 1, "DRAWTWO": 2, "DRAWTHREE": 3}
    street_map = {
        index: draws[name.upper()] for index, name in enumerate(hand.actionStreets[1:]) if name.upper() in draws
    }
    events = [
        DrawTransitionEvent(
            int(row["actionNo"]),
            street_map.get(int(row["street"]), 0),
            str(row.get("player") or ""),
            str(row.get("actionType") or "").casefold(),
            row.get("numDiscarded"),
            row.get("toCall"),
            bool(row.get("allIn")),
        )
        for row in sorted(actions.values(), key=lambda row: int(row["actionNo"]))
    ]
    if situations is None:
        stats = getattr(hand, "stats", None)
        # Reuse only the exact prepared rows and player state. External or
        # modified inputs must still be reconstructed from their own evidence.
        if (stats is not None and stats.getHandsActions() is actions and stats.getHandsPlayers() is players
                and stats.getNormalizedActionRows() is not None):
            situations = stats.getSituations()
        else:
            situations = enumerate_situations(hand, players, actions)
    positions = {s.action_no: s.in_position_vs_facing for s in situations}
    return events, positions


def _transition_still_valid(ref: DrawDecisionReference, hand: Any) -> bool:
    from .draw_transitions import classify_draw_transitions

    try:
        stats = prepared_draw_stats(hand)
        if stats is None:
            return False
        players, actions = stats.getHandsPlayers(), stats.getHandsActions()
        events, positions = transition_inputs(hand, players, actions)
        return (
            sum(
                (row.kind, row.player_id, row.draw_number, row.source_action_no)
                == (ref.transition_kind, ref.player_id, ref.draw_number, ref.action_no)
                for row in classify_draw_transitions(ref.variant, events, positions)
            )
            == 1
        )
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
        return False


def _loaded_identity_matches(ref: DrawDecisionReference, hand: Any, contexts: Any) -> bool:
    return not (
        not ref.valid()
        or hand is None
        or contexts is None
        or contexts.hand is not hand
        or not contexts.consistent
        or not _same(getattr(hand, "handid_selected", None), ref.database_hand_id)
        or not _same(getattr(hand, "handid", None), ref.site_hand_id)
        or getattr(hand, "sitename", None) != ref.site_name
        or (getattr(hand, "gametype", None) or {}).get("category") != ref.variant
        or not _same(persisted_identity(hand, ref.action_no), ref.source_identity)
    )


def _action_matches(ref: DrawDecisionReference, action: Any) -> bool:
    return (action.action_no, action.actor, action.street_index, action.street_action_no, action.word) == (
        ref.action_no,
        ref.player_id,
        ref.street,
        ref.street_action_index + 1,
        ref.action_type,
    )


def _source_matches(ref: DrawDecisionReference, action: Any, hand: Any) -> bool:
    draw_streets = {"DRAWONE": 1, "DRAWTWO": 2, "DRAWTHREE": 3}
    return (
        _action_matches(ref, action)
        and draw_streets.get(action.street.upper()) == ref.draw_number
        and (ref.transition_kind is None or _transition_still_valid(ref, hand))
    )


def _context_matches(ref: DrawDecisionReference, context: Any, action: Any, index: int) -> bool:
    from .replay_context import PHASE_PRE_ACTION

    if context is None or context.next_action is None:
        return False
    if (
        context.phase != PHASE_PRE_ACTION
        or context.frame_index != index
        or context.db_hand_id != ref.database_hand_id
        or context.site_hand_no != str(ref.site_hand_id)
    ):
        return False
    next_action = context.next_action
    return (
        context.actions_applied == ref.action_no - 1
        and len(context.history) == ref.action_no - 1
        and next_action.street == action.street
        and (next_action.action_no, next_action.actor, next_action.street_index, next_action.street_action_no)
        == (ref.action_no, ref.player_id, ref.street, ref.street_action_index + 1)
    )


def verified_draw_frame(ref: DrawDecisionReference, hand: Any, contexts: Any) -> int | None:
    """Resolve against the newly loaded hand and its actual replay timeline."""
    from .replay_context import STEP_ACTION

    if not _loaded_identity_matches(ref, hand, contexts) or ref.action_no > len(contexts.stream):
        return None
    action = contexts.stream[ref.action_no - 1]
    if not _source_matches(ref, action, hand):
        return None
    matches = [
        i for i, step in enumerate(contexts.steps) if step.kind == STEP_ACTION and step.actions_applied == ref.action_no
    ]
    if len(matches) != 1 or matches[0] == 0:
        return None
    index = matches[0] - 1
    context = contexts.at(index)
    if not _context_matches(ref, context, action, index):
        return None
    if ref.opponent_id is not None:
        seat = context.seat(ref.opponent_id)
        if seat is None or seat.status == "folded":
            return None
    return index
