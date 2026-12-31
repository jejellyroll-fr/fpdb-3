"""Read-only, source-bound explanations for two NLHE opener decisions."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import uuid
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from .draw_decision_reference import persisted_identities
from .Hand import hand_factory
from .raise_eligibility import _decision_source_context, hand_decision_timeline
from .research_draw_advantage import _DRAW_EVIDENCE_FILTERS
from .research_draw_stream import _consistent_draw_read, _selection_pages
from .research_hand_batch import BATCH_SIZE, MIN_BATCH_HANDS, BatchHandLoader, _BatchDatabase

OPENER_FOUR_BET = "explained_opener_four_bet"
OPENER_FOLD_TO_THREE_BET = "explained_opener_fold_to_three_bet"
VERSIONS = {
    OPENER_FOUR_BET: "nlhe-opener-four-bet/1",
    OPENER_FOLD_TO_THREE_BET: "nlhe-opener-fold-to-three-bet/1",
}
DEFINITION_VERSION = "research-opener-rates/1"
STATES = ("eligible", "excluded", "unknown", "unsupported")
_AGGRESSIVE = {"raises", "bets", "completes"}
_ACTION_IDS = {"calls": 6, "raises": 7, "bets": 8, "folds": 10, "checks": 11}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class DecisionReference:  # pylint: disable=too-many-instance-attributes
    database_hand_id: int
    room: str
    site_hand: str
    player: str
    seat: int
    street: str
    action_no: int
    street_index: int
    source_prefix: str
    metric: str
    rule_version: str
    snapshot: str


@dataclass(frozen=True)
class Explanation:  # pylint: disable=too-many-instance-attributes
    reference: DecisionReference | None
    database_hand_id: int
    player: str
    action_no: int
    state: str
    reason: str
    observed: str | None
    numerator: bool
    facing_action: int | None = None
    facing_seat: int | None = None
    live_price: str | None = None
    to_call: str | None = None
    remaining_stack: str | None = None
    responders: tuple[str, ...] | None = None
    can_fold: bool | None = None
    can_raise: bool | None = None
    legality_version: str | None = None


def _money(value: Any) -> str | None:
    return None if value is None else format(Decimal(str(value)).normalize(), "f")


def source_prefix(hand: Any, action_no: int) -> str | None:
    """Bind the saved action and every preceding source action to the seats and game."""
    rows = persisted_identities(hand)
    if action_no < 1 or any(n not in rows for n in range(1, action_no + 1)):
        return None
    game = getattr(hand, "gametype", {})
    game_key = tuple(game.get(k) for k in ("base", "category", "limitType", "currency"))
    blinds = tuple(_money(game.get(k)) for k in ("sb", "bb"))
    seats = [(seat, name, _money(stack), sitout) for seat, name, stack, sitout
             in getattr(hand, "_source_seats", ())]
    actions = [(*rows[n][:6], _money(rows[n][6]), _money(rows[n][7]), *rows[n][8:])
               for n in range(1, action_no + 1)]
    return _digest((getattr(hand, "sitename", None), str(getattr(hand, "handid", "")),
                    game_key, blinds, seats, actions))


def verify_reference(hand: Any, ref: DecisionReference) -> bool:
    """Reject missing, changed or ambiguous saved actions before seeking a replay."""
    if getattr(hand, "handid_selected", None) != ref.database_hand_id:
        return False
    if ref.metric not in VERSIONS or ref.rule_version != VERSIONS[ref.metric]:
        return False
    if not ref.snapshot or ref.street != "PREFLOP" or ref.action_no < 1:
        return False
    if getattr(hand, "sitename", None) != ref.room or str(getattr(hand, "handid", "")) != ref.site_hand:
        return False
    if source_prefix(hand, ref.action_no) != ref.source_prefix:
        return False
    row = persisted_identities(hand).get(ref.action_no)
    source = _decision_source_context(hand)
    return bool(row and source and source[3].get(ref.player) == ref.seat
                and row[:4] == (ref.action_no, ref.street_index + 1, 0, ref.player))


def _four_bet_classification(decision: Any, action_kind: str) -> tuple[str, str, bool]:
    if action_kind in _AGGRESSIVE and decision.can_raise is not True:
        return "unknown", "inconsistent_observed_action", False
    if decision.can_raise is None:
        return "unknown", "unknown_raise_rights", False
    if not decision.responders:
        return "excluded", "no_responsive_opponent", False
    if not decision.can_raise or decision.remaining_stack <= decision.to_call:
        return "excluded", "raise_unavailable", False
    return "eligible", "legal_four_bet_opportunity", action_kind in _AGGRESSIVE


def _classification(metric: str, decision: Any, valid: bool, action_kind: str,
                    unsupported: str | None) -> tuple[str, str, bool]:
    if unsupported == "unsupported_betting_structure":
        return "unsupported", unsupported, False
    if not valid or not decision or not decision.source_id:
        return "unknown", unsupported or "unverified_source_action", False
    if metric == OPENER_FOUR_BET:
        return _four_bet_classification(decision, action_kind)
    if decision.can_fold is None:
        return "unknown", "unknown_fold_rights", False
    if not decision.can_fold:
        return "excluded", "fold_unavailable", False
    return "eligible", "legal_fold_response", action_kind == "folds"


def _explain_action(hand: Any, hid: int, player: str, action_no: int, index: int, kind: str, metric: str,
                    snapshot: str, source: Any, rows: Any, timeline: Any) -> Explanation:
    row = rows.get(action_no)
    prefix = source_prefix(hand, action_no)
    seat = source[3].get(player) if source else None
    valid = (row and row[:4] == (action_no, index + 1, 0, player)
             and row[5] == _ACTION_IDS.get(kind) and prefix and seat)
    street = hand.actionStreets[1]
    ref = None
    if valid and source is not None and seat is not None and prefix is not None:
        ref = DecisionReference(hid, source[0], source[1], player, seat,
                                street, action_no, index, prefix, metric, VERSIONS[metric], snapshot)
    decision = (timeline.decisions or {}).get((street, index))
    valid = bool(valid and decision and decision.source_id and decision.source_id.source_action == action_no
                 and decision.source_id.seat == seat)
    state, reason, event = _classification(metric, decision, valid, kind, timeline.unsupported_reason)
    facts = {}
    if decision and valid:
        facts = {
            "facing_action": decision.facing_source_action, "facing_seat": decision.facing_seat,
            "live_price": _money(decision.live_price), "to_call": _money(decision.to_call),
            "remaining_stack": _money(decision.remaining_stack), "responders": decision.responders,
            "can_fold": decision.can_fold, "can_raise": decision.can_raise, "legality_version": decision.rule_version,
        }
    return Explanation(ref, hid, player, action_no, state, reason, kind, event, **facts)


def _validate_selected(rows: Any, selected: set[tuple[str, int]]) -> None:
    if any(action not in rows or rows[action][3] != player for player, action in selected):
        raise ValueError("Selected decision identity could not be reconstructed; restart the study")


def _validate_preflop(rows: Any, selected: set[tuple[str, int]], preflop: Any, offset: int) -> None:
    for player, number in selected:
        row = rows[number]
        if row[2] == 0:
            index = row[1] - 1
            if not 0 <= index < len(preflop) or preflop[index][0] != player or number != offset + index + 1:
                raise ValueError("Selected preflop action could not be reconstructed; restart the study")


def _nlhe_filters(filters: Mapping[str, Any]) -> dict[str, Any]:
    if any(filters.get(key) is not None for key in _DRAW_EVIDENCE_FILTERS):
        raise ValueError("Explained NLHE rates do not support draw filters")
    # These fields depend on the response or later outcome. Applying them
    # before reconstruction can remove unknown and excluded opportunities.
    outcome_filters = {"action_taken", "response", "enum_response", "all_in", "showdown_seen", "showdown_win"}
    if any(filters.get(key) is not None for key in outcome_filters):
        raise ValueError("Explained NLHE rates do not support outcome filters")
    effective = dict(filters)
    for key, value in (("game", "holdem"), ("limit", "nl"), ("street", "preflop")):
        supplied = effective.get(key)
        values = supplied if isinstance(supplied, (list, tuple, set)) else [supplied]
        if supplied and any(item != value for item in values):
            raise ValueError("These explanations require NLHE preflop filters")
        effective[key] = [value]
    return effective


def explain_hand(hand: Any, database_hand_id: int, selected: set[tuple[str, int]],
                 metric: str, snapshot: str) -> list[Explanation]:
    """Explain only selected opener responses to the first preflop three-bet."""
    if metric not in VERSIONS:
        raise ValueError("Unknown explanation metric")
    if hand is None:
        raise ValueError("Selected hand could not be reconstructed; restart the study")
    game = getattr(hand, "gametype", {})
    if (game.get("base"), game.get("category"), game.get("limitType")) != ("hold", "holdem", "nl"):
        raise ValueError("Selected hand is not NLHE; restart the study")
    timeline = hand_decision_timeline(hand)
    source = _decision_source_context(hand)
    if source and len(source[3]) != len(getattr(hand, "_source_seats", ())):
        source = None
    rows = persisted_identities(hand)
    _validate_selected(rows, selected)
    street = hand.actionStreets[1]
    action_no = len(hand.actions.get(hand.actionStreets[0], ()))
    preflop = hand.actions.get(street, ())
    _validate_preflop(rows, selected, preflop, action_no)
    opener = None
    raises = 0
    results = []
    for index, action in enumerate(preflop):
        action_no += 1
        player, kind = action[:2]
        if raises == 2 and player == opener and (player, action_no) in selected:
            results.append(_explain_action(hand, database_hand_id, player, action_no, index, kind,
                                           metric, snapshot, source, rows, timeline))
        if kind in _AGGRESSIVE:
            if raises == 0:
                opener = player
            raises += 1
            if raises >= 3:
                break
    return results


def _check_selection_limit(db: Any, filters: Mapping[str, Any], limit: int,
                           cancelled: Callable[[], bool] | None) -> None:
    from . import analytics_query as analytics

    if cancelled and cancelled():
        raise InterruptedError("Research cancelled")
    probe = analytics.Query(metric="opportunities", filters=filters, limit=limit + 1)
    if len(analytics.run_decision_ids(db, probe)) > limit:
        raise ValueError(f"Preview exceeds {limit:,} decisions. Narrow the population filters.")


class ExplanationHandle:  # pylint: disable=too-many-instance-attributes
    """Own a bounded, local decision ledger until the result is replaced."""
    def __init__(self, db: Any, filters: Mapping[str, Any], metric: str, *,
                 cancelled: Callable[[], bool] | None = None, batch_size: int = 128, min_sample: int = 1,
                 max_selected: int | None = None, use_batch: bool = True):
        if metric not in VERSIONS or batch_size < 1 or (max_selected is not None and max_selected < 1):
            raise ValueError("Invalid explanation request")
        effective = _nlhe_filters(filters)
        # The ledger remains available until close() releases the directory.
        self.directory = tempfile.TemporaryDirectory(prefix="fpdb-explanations-")  # pylint: disable=consider-using-with
        self.connection = sqlite3.connect(self.directory.name + "/ledger.sqlite", check_same_thread=False)
        self.connection.execute("CREATE TABLE ledger (seq INTEGER PRIMARY KEY, hid INTEGER, player TEXT, "
                                "action INTEGER, state TEXT, payload TEXT, UNIQUE(hid, player, action))")
        self.metric = metric
        self.filters = json.loads(json.dumps(dict(filters), default=str))
        self.snapshot = _digest((DEFINITION_VERSION, metric, VERSIONS[metric], self.filters, uuid.uuid4().hex))
        self.counts = Counter(dict.fromkeys(STATES, 0))
        self.numerator = 0
        self.min_sample = max(1, min_sample)
        self.hands = 0
        self.candidates = 0
        reads: Counter[str] = Counter()
        fallbacks: Counter[tuple[str, str]] = Counter()
        self.read_diagnostics: dict[str, Any] = {}
        self._closed = False
        try:
            with _consistent_draw_read(db, custom_loader=False) as pinned:
                if max_selected is not None:
                    _check_selection_limit(pinned, effective, max_selected, cancelled)
                for selected in _selection_pages(pinned, effective, batch_size):
                    if cancelled and cancelled():
                        raise InterruptedError("Research cancelled")
                    batched = use_batch and len(selected) >= MIN_BATCH_HANDS
                    loader = BatchHandLoader(
                        pinned, tuple(selected), min(batch_size, BATCH_SIZE),
                        allowed_variants=frozenset({"holdem"}), required_limit_type="nl",
                    ) if batched else None
                    # Individual reads need the same optional-query rollback
                    # protection as batched reads while the snapshot is open.
                    individual = _BatchDatabase(pinned, ()) if loader is None else None
                    for hid, actions in selected.items():
                        if cancelled and cancelled():
                            raise InterruptedError("Research cancelled")
                        hand = loader(hid) if loader else hand_factory(hid, pinned.config, individual)
                        self._record_hand(hand, hid, actions, metric)
                    if loader:
                        reads.update(loader.read_counts)
                        fallbacks.update(loader.fallback_counts)
            if reads or fallbacks:
                self.read_diagnostics = {
                    "batch_queries": dict(sorted(reads.items())),
                    "fallbacks": [{"operation": operation, "reason": reason, "count": count}
                                  for (operation, reason), count in sorted(fallbacks.items())],
                }
            self.connection.commit()
        except BaseException:
            self.close()
            raise

    def _record_hand(self, hand: Any, hid: int, actions: set[tuple[str, int]], metric: str) -> None:
        records = explain_hand(hand, hid, actions, metric, self.snapshot)
        self.hands += bool(records)
        for record in records:
            self.counts[record.state] += 1
            self.numerator += record.numerator
            self.candidates += 1
            self.connection.execute("INSERT INTO ledger(hid,player,action,state,payload) VALUES(?,?,?,?,?)",
                (hid, record.player, record.action_no, record.state, json.dumps(asdict(record))))

    @property
    def rate(self) -> float | None:
        eligible = self.counts["eligible"]
        return self.numerator / eligible if eligible >= self.min_sample else None

    def page(self, offset: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        if offset < 0 or not 1 <= limit <= 500:
            raise ValueError("Invalid page")
        rows = self.connection.execute("SELECT payload FROM ledger ORDER BY seq LIMIT ? OFFSET ?", (limit, offset))
        return [json.loads(row[0]) for row in rows]

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self.connection.close()
            self.directory.cleanup()
