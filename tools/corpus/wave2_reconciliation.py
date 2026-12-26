"""Headless comparison of independently labelled decisions and consumer evidence.

The caller supplies reviewed expectations and explicitly selects fields supported
by each projection. This module never derives poker legality from production
flags. Player IDs must be redacted seat aliases before exporting findings.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from fpdb_3_legacy.decision_identity import DecisionId, canonical_variant

STREETS = ("preflop", "flop", "turn", "river")


class State(StrEnum):
    ELIGIBLE = "eligible"
    EXCLUDED = "excluded"
    UNKNOWN = "unknown"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, order=True)
class DecisionKey(DecisionId):
    """Source action number is global to the hand, never street-local."""

    def __post_init__(self):
        # Accept the previous JSON format's numeric streets at the boundary.
        if isinstance(self.street, int):
            if not 0 <= self.street < len(STREETS):
                raise ValueError("unsupported street")
            object.__setattr__(self, "street", STREETS[self.street])
        if self.street not in STREETS or self.source_action < 1:
            raise ValueError("invalid source action identity")

    @property
    def action_no(self) -> int:
        return self.source_action

    @classmethod
    def from_decision(cls, decision: DecisionId) -> DecisionKey:
        return cls(decision.room, decision.hand, decision.variant, decision.seat,
                   decision.street, decision.source_action, decision.statistic, decision.rule_version)

    def hand_key(self) -> tuple[str, str, str, int, str, str]:
        return self.room, self.hand, self.variant, self.seat, self.statistic, self.rule_version


@dataclass(frozen=True)
class Evidence:
    key: DecisionKey
    facts: Mapping[str, Any]


@dataclass(frozen=True)
class Difference:
    key: DecisionKey
    field: str
    expected: Any
    actual: Any
    layer: str | None = None


_MISSING = {"availability": "missing"}


def _index(rows: Iterable[Evidence], side: str, differences: list[Difference]) -> dict[DecisionKey, Evidence]:
    groups: dict[DecisionKey, list[Evidence]] = defaultdict(list)
    for row in rows:
        groups[row.key].append(row)
    indexed: dict[DecisionKey, Evidence] = {}
    for key, group in sorted(groups.items()):
        # A conflicting duplicate must give the same finding in either input order.
        group.sort(key=lambda row: repr(sorted(row.facts.items())))
        indexed[key] = group[0]
        if len(group) < 2:
            continue
        differences.append(Difference(key, "duplicate_" + side, False, True))
        for field in sorted(set().union(*(row.facts.keys() for row in group))):
            values = []
            for row in group:
                value = row.facts.get(field, _MISSING)
                if not any(type(value) is type(v) and value == v for v in values):
                    values.append(value)
            for value in values[1:]:
                differences.append(Difference(key, "duplicate_" + side + "_" + field, values[0], value))
    return indexed


def reconcile(
    expected: Iterable[Evidence], actual: Iterable[Evidence], *, fields: Iterable[str],
    hand_order: Mapping[tuple[str, str], int] | None = None, layer: str | None = None,
) -> list[Difference]:
    """Compare both set differences and selected facts before any aggregation.

    Absent fields and explicit None are distinct. Fields must be selected by the
    caller for each layer, because a stored hand flag cannot prove action facts.
    """
    differences: list[Difference] = []
    left = _index(expected, "expected", differences)
    right = _index(actual, "actual", differences)
    selected = tuple(fields)
    for key in sorted(left.keys() | right.keys()):
        if key not in left:
            differences.append(Difference(key, "decision", _MISSING, "present"))
        elif key not in right:
            differences.append(Difference(key, "decision", "present", _MISSING))
        else:
            for field in selected:
                a = left[key].facts.get(field, _MISSING)
                b = right[key].facts.get(field, _MISSING)
                if a is _MISSING and b is _MISSING:
                    differences.append(Difference(key, field, "required", _MISSING))
                elif type(a) is not type(b) or a != b:
                    differences.append(Difference(key, field, a, b))
    return _order_differences(differences, hand_order, layer)


def _order_differences(
    differences: list[Difference], hand_order: Mapping[tuple[str, str], int] | None, layer: str | None,
) -> list[Difference]:
    if hand_order is not None:
        hands = {(d.key.room, d.key.hand) for d in differences}
        if any(hand not in hand_order for hand in hands):
            raise ValueError("Source chronology is missing a hand")
        ranks = [hand_order[hand] for hand in hands]
        if any(not isinstance(rank, int) or isinstance(rank, bool) for rank in ranks) or len(set(ranks)) != len(ranks):
            raise ValueError("Source chronology must uniquely order hands")
    if layer is not None:
        differences = [replace(d, layer=layer) for d in differences]
    return sorted(
        differences,
        key=lambda d: (
            (hand_order[(d.key.room, d.key.hand)],) if hand_order is not None else (d.key.room, d.key.hand)
        ) + (
            d.key.variant, STREETS.index(d.key.street), d.key.action_no, d.key.seat, d.key.statistic, d.key.rule_version, d.field,
        ),
    )

def first_difference(
    expected: Iterable[Evidence], actual: Iterable[Evidence], *, fields: Iterable[str],
    hand_order: Mapping[tuple[str, str], int] | None = None, layer: str | None = None,
) -> Difference | None:
    """Return the earliest divergence, requiring source chronology across hands."""
    differences = reconcile(expected, actual, fields=fields, hand_order=hand_order, layer=layer)
    if hand_order is None and len({(d.key.room, d.key.hand) for d in differences}) > 1:
        raise ValueError("Source chronology is required to identify the first difference")
    return differences[0] if differences else None


@dataclass(frozen=True)
class Layer:
    """A consumer projection with only the fields that it actually retains."""
    name: str
    rows: Iterable[Evidence]
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Finding:
    key: DecisionKey
    field: str
    first_layer: str
    expected: Any
    observed: Any
    cause: str
    downstream: tuple[str, ...]


def reconcile_layers(
    source: Iterable[Evidence], layers: Iterable[Layer], *,
    hand_order: Mapping[tuple[str, str], int] | None = None,
) -> list[Finding]:
    """Compare each lossless projection to source, in actual pipeline order.

    Aggregate consumers must instead use the hand or cache projections below.
    Downstream names identify observed discrepancies for the same decision,
    not proof that one discrepancy caused another.
    """
    source = list(source)
    findings: dict[tuple[DecisionKey, str], Finding] = {}
    names: set[str] = set()
    for layer in layers:
        if layer.name in names:
            raise ValueError("duplicate layer name")
        names.add(layer.name)
        for diff in reconcile(source, layer.rows, fields=layer.fields, hand_order=hand_order, layer=layer.name):
            identity = (diff.key, diff.field)
            if identity in findings:
                previous = findings[identity]
                findings[identity] = replace(previous, downstream=previous.downstream + (layer.name,))
            else:
                cause = ("missing or unexpected decision" if diff.field == "decision"
                         else "duplicate decision" if diff.field.startswith("duplicate_")
                         else "fact mismatch")
                findings[identity] = Finding(diff.key, diff.field, layer.name, diff.expected, diff.actual, cause, ())
    # Preserve the source chronology within the first failing layer.
    return list(findings.values())


HandKey = tuple[str, str, str, int, str, str]


@dataclass(frozen=True)
class HandFlags:
    chance: bool | None
    done: bool | None


def project_hand_flags(rows: Iterable[Evidence]) -> dict[HandKey, HandFlags]:
    """Project source decisions to the player/hand grain stored by HandsPlayers."""
    groups = aggregate(rows, grain="hand")
    return {
        key: HandFlags(True if c.eligible else None, True if c.done else None)
        if c.unknown or c.unsupported else HandFlags(bool(c.eligible), bool(c.done))
        for key, c in groups.items()
    }


_HAND_COLUMNS = {
    "rfi": ("raiseFirstInChance", "raisedFirstIn"),
    "open_limp": ("street0OpenLimpChance", "street0OpenLimp"),
    "squeeze": ("street0_SqueezeChance", "street0_SqueezeDone"),
    "opener_4bet": ("street0_4BChance", "street0_4BDone"),
    "fold_to_3bet": ("street0_FoldTo3BChance", "street0_FoldTo3BDone"),
}
_STAT_ORDER = tuple(_HAND_COLUMNS)
_SELECTION_SIZE = 32

# All identifiers are fixed here. Values are bound separately, and short
# batches are padded with NULL, which cannot match an IN predicate.
_HAND_QUERY = (
    "SELECT s.name, h.siteHandNo, g.category, g.limitType, hp.seatNo, "
    "hp.raiseFirstInChance, hp.raisedFirstIn, hp.street0OpenLimpChance, hp.street0OpenLimp, "
    "hp.street0_SqueezeChance, hp.street0_SqueezeDone, hp.street0_4BChance, hp.street0_4BDone, "
    "hp.street0_FoldTo3BChance, hp.street0_FoldTo3BDone "
    "FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId "
    "JOIN Gametypes g ON g.id = h.gametypeId JOIN Sites s ON s.id = g.siteId "
    "WHERE s.name = ? AND h.siteHandNo IN ("
    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
_CACHE_QUERIES = {
    "HudCache": (
        "SELECT playerId, gametypeId, position, raiseFirstInChance, raisedFirstIn, "
        "street0OpenLimpChance, street0OpenLimp, street0_SqueezeChance, street0_SqueezeDone, "
        "street0_4BChance, street0_4BDone, street0_FoldTo3BChance, street0_FoldTo3BDone "
        "FROM HudCache WHERE playerId IN ("
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) AND gametypeId IN ("
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    ),
    "PositionsCache": (
        "SELECT playerId, gametypeId, position, raiseFirstInChance, raisedFirstIn, "
        "NULL, NULL, street0_SqueezeChance, street0_SqueezeDone, "
        "street0_4BChance, street0_4BDone, street0_FoldTo3BChance, street0_FoldTo3BDone "
        "FROM PositionsCache WHERE playerId IN ("
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) AND gametypeId IN ("
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    ),
}
_POSITION_OPEN_LIMP_QUERY = (
    "SELECT playerId, gametypeId, position, raiseFirstInChance, raisedFirstIn, "
    "street0OpenLimpChance, street0OpenLimp, street0_SqueezeChance, street0_SqueezeDone, "
    "street0_4BChance, street0_4BDone, street0_FoldTo3BChance, street0_FoldTo3BDone "
    "FROM PositionsCache WHERE playerId IN ("
    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) AND gametypeId IN ("
    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def _selection_batches(values: tuple) -> Iterable[tuple]:
    for start in range(0, len(values), _SELECTION_SIZE):
        batch = values[start:start + _SELECTION_SIZE]
        yield batch + (None,) * (_SELECTION_SIZE - len(batch))


def _stored_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, int) or value not in (0, 1):
        raise ValueError("stored flag must be 0, 1 or NULL")
    return bool(value)


def _variant(category: str, limit: str) -> str:
    return canonical_variant(category, limit) or "unsupported"


def read_source_actions(cursor: Any, *, table: str, hand_id: int, room: str,
                        site_name: str, hand: str, variant: str, rule_version: str) -> list[Evidence]:
    """Read voluntary action or situation facts from one explicitly identified SQLite hand."""
    if table == "HandsActions":
        query = (
            "SELECT s.name, h.siteHandNo, g.category, g.limitType, hp.seatNo, a.street, a.actionNo, "
            "a.actionType, a.facingActionType, a.facingAmount "
            "FROM HandsActions a JOIN Hands h ON h.id=a.handId "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId "
            "LEFT JOIN HandsPlayers hp ON hp.handId=a.handId AND hp.playerId=a.playerId "
            "WHERE a.handId=? AND a.street>=0 ORDER BY a.actionNo"
        )
        fields = ("action", "facing_action", "facing_amount")
    elif table == "HandsSituations":
        query = (
            "SELECT s.name, h.siteHandNo, g.category, g.limitType, hp.seatNo, a.street, a.actionNo, "
            "a.facingAction, a.facingAmount, a.toCall "
            "FROM HandsSituations a JOIN Hands h ON h.id=a.handId "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId "
            "LEFT JOIN HandsPlayers hp ON hp.handId=a.handId AND hp.playerId=a.playerId "
            "WHERE a.handId=? AND a.street>=0 ORDER BY a.actionNo"
        )
        fields = ("facing_action", "facing_amount", "to_call")
    else:
        raise ValueError("unsupported action table")
    cursor.execute(query, (hand_id,))
    result = []
    for site, number, category, limit, seat, street, action, *facts in cursor.fetchall():
        if (site, str(number), _variant(category, limit)) != (site_name, hand, variant) or seat is None:
            raise ValueError("stored action identity does not match the selected hand")
        key = DecisionKey(room, hand, variant, int(seat), int(street), int(action), "source_action", rule_version)
        result.append(Evidence(key, dict(zip(fields, facts, strict=True))))
    return result


def read_hand_flags(cursor: Any, *, hands: Iterable[str], room: str, variant: str,
                    statistics: Iterable[str], rule_version: str,
                    site_name: str | None = None) -> dict[HandKey, HandFlags]:
    """Read SQLite HandsPlayers for a bounded, explicitly selected room and variant.

    HandsPlayers does not store rule versions. The caller must supply the
    independently established version of the imported data.
    """
    hands, statistics = tuple(hands), tuple(statistics)
    if not hands or not statistics:
        return {}
    if len(set(hands)) != len(hands) or len(set(statistics)) != len(statistics):
        raise ValueError("duplicate selection")
    if any(stat not in _HAND_COLUMNS for stat in statistics):
        raise ValueError("unsupported stored statistic")
    result: dict[HandKey, HandFlags] = {}
    for batch in _selection_batches(hands):
        cursor.execute(_HAND_QUERY, (site_name or room, *batch))
        for _site, hand, category, limit, seat, *values in cursor.fetchall():
            actual_variant = _variant(category, limit)
            if actual_variant != variant:
                continue
            for stat in statistics:
                i = _STAT_ORDER.index(stat)
                key = (room, str(hand), actual_variant, int(seat), stat, rule_version)
                if key in result:
                    raise ValueError("duplicate stored player/hand")
                result[key] = HandFlags(_stored_bool(values[2 * i]), _stored_bool(values[2 * i + 1]))
    return result


@dataclass(frozen=True)
class HandDifference:
    key: HandKey
    expected: HandFlags | None
    observed: HandFlags | None


def compare_hand_flags(expected: Mapping[HandKey, HandFlags],
                       observed: Mapping[HandKey, HandFlags]) -> list[HandDifference]:
    return [HandDifference(key, expected.get(key), observed.get(key))
            for key in sorted(expected.keys() | observed.keys()) if expected.get(key) != observed.get(key)]


CacheKey = tuple[int, int, str | None, str, str]


@dataclass(frozen=True)
class CacheCounts:
    chance: int | None
    done: int | None


def _add_counts(a: CacheCounts, b: CacheCounts) -> CacheCounts:
    return CacheCounts(
        None if a.chance is None or b.chance is None else a.chance + b.chance,
        None if a.done is None or b.done is None else a.done + b.done,
    )


def project_cache_counts(
    flags: Mapping[HandKey, HandFlags],
    identities: Mapping[tuple[str, str, str, int], tuple[int, int, str | None]], *,
    by_position: bool,
) -> dict[CacheKey, CacheCounts]:
    """Project hand flags to cache grain using separately checked player/game IDs.

    The identity map supplies database player ID, game type ID and source
    position for each room/hand/variant/seat. An unmapped identity is an error.
    """
    result: dict[CacheKey, CacheCounts] = {}
    for (room, hand, variant, seat, stat, version), flag in flags.items():
        player, game, position = identities[(room, hand, variant, seat)]
        key = (player, game, position if by_position else None, stat, version)
        value = CacheCounts(None if flag.chance is None else int(flag.chance),
                            None if flag.done is None else int(flag.done))
        result[key] = _add_counts(result.get(key, CacheCounts(0, 0)), value)
    return result


def read_cache_counts(cursor: Any, *, table: str, player_ids: Iterable[int], game_ids: Iterable[int],
                      statistics: Iterable[str], rule_version: str,
                      by_position: bool) -> dict[CacheKey, CacheCounts]:
    """Read SQLite cache projections at their declared grain, preserving NULLs."""
    players, games, statistics = tuple(player_ids), tuple(game_ids), tuple(statistics)
    if table not in ("HudCache", "PositionsCache"):
        raise ValueError("unsupported cache")
    if any(stat not in _HAND_COLUMNS for stat in statistics):
        raise ValueError("unsupported stored statistic")
    if not players or not games or not statistics:
        return {}
    if any(len(set(values)) != len(values) for values in (players, games, statistics)):
        raise ValueError("duplicate selection")
    result: dict[CacheKey, CacheCounts] = {}
    # Older PositionsCache schemas do not have open-limp columns. Select
    # them only when requested, preserving the database's missing-column error.
    query = _POSITION_OPEN_LIMP_QUERY if table == "PositionsCache" and "open_limp" in statistics else _CACHE_QUERIES[table]
    for player_batch in _selection_batches(players):
        for game_batch in _selection_batches(games):
            cursor.execute(query, (*player_batch, *game_batch))
            for player, game, position, *values in cursor.fetchall():
                for stat in statistics:
                    i = _STAT_ORDER.index(stat)
                    chance, done = values[2 * i:2 * i + 2]
                    if any(v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0)
                           for v in (chance, done)):
                        raise ValueError("invalid cache count")
                    key = (player, game, position if by_position else None, stat, rule_version)
                    result[key] = _add_counts(result.get(key, CacheCounts(0, 0)), CacheCounts(chance, done))
    return result


@dataclass(frozen=True)
class Counts:
    done: int
    eligible: int
    excluded: int
    unknown: int
    unsupported: int

    @property
    def rate(self) -> float | None:
        return self.done / self.eligible if self.eligible and not (self.unknown or self.unsupported) else None


def _classification(row: Evidence) -> tuple[State, bool | None]:
    state = State(row.facts["state"])
    done = row.facts.get("done")
    if state is State.ELIGIBLE and not isinstance(done, bool):
        raise ValueError("eligible decision requires a known boolean event")
    if state in {State.UNKNOWN, State.UNSUPPORTED} and done is not None:
        raise ValueError("unavailable decision cannot have a known event")
    if state is State.EXCLUDED and done is not False and done is not None:
        raise ValueError("excluded decision cannot contribute an event")
    return state, done


def _counts(values: list[tuple[State, bool | None]], grain: str) -> Counts:
    if grain == "hand":
        states = [state for state, _ in values]
        eligible = State.ELIGIBLE in states
        return Counts(
            int(any(done is True for state, done in values if state is State.ELIGIBLE)),
            int(eligible),
            int(all(state is State.EXCLUDED for state in states)),
            int(State.UNKNOWN in states),
            int(State.UNSUPPORTED in states),
        )
    return Counts(
        sum(done is True for state, done in values if state is State.ELIGIBLE),
        sum(state is State.ELIGIBLE for state, _ in values),
        sum(state is State.EXCLUDED for state, _ in values),
        sum(state is State.UNKNOWN for state, _ in values),
        sum(state is State.UNSUPPORTED for state, _ in values),
    )


def aggregate(rows: Iterable[Evidence], *, grain: str) -> dict[tuple[str, str, str, int, str, str], Counts]:
    """Project labelled decisions to player/hand or decision counts.

    For hand grain, a known eligible decision establishes the opportunity and
    any known eligible event establishes the flag. Unknown/unsupported decisions
    remain visible as incomplete hand counts even alongside a known opportunity.
    For decision grain each action contributes separately.
    """
    if grain not in {"hand", "decision"}:
        raise ValueError("grain must be hand or decision")
    differences: list[Difference] = []
    indexed = _index(rows, "input", differences)
    if differences:
        raise ValueError("duplicate decision")
    groups: dict[tuple[str, str, str, int, str, str], list[tuple[State, bool | None]]] = defaultdict(list)
    for row in indexed.values():
        groups[row.key.hand_key()].append(_classification(row))
    return {key: _counts(values, grain) for key, values in groups.items()}


def summarize(rows: Iterable[Evidence], *, grain: str) -> dict[tuple[str, str, str | None, str, str], Counts]:
    """Group counts by room, variant, position, statistic and rule version."""
    groups: dict[tuple[str, str, str | None, str, str], list[Evidence]] = defaultdict(list)
    positions: dict[tuple[str, str, str, int, str, str], str | None] = {}
    for row in rows:
        position = row.facts.get("position")
        if position is not None and not isinstance(position, str):
            raise ValueError("position must be a string or unavailable")
        hand_key = row.key.hand_key()
        if hand_key in positions and positions[hand_key] != position:
            raise ValueError("inconsistent position within a player/hand")
        positions[hand_key] = position
        groups[(row.key.room, row.key.variant, position, row.key.statistic, row.key.rule_version)].append(row)
    result = {}
    for key, group in groups.items():
        counts = aggregate(group, grain=grain).values()
        result[key] = Counts(
            sum(c.done for c in counts),
            sum(c.eligible for c in counts),
            sum(c.excluded for c in counts),
            sum(c.unknown for c in counts),
            sum(c.unsupported for c in counts),
        )
    return result


def _load(path: str) -> list[Evidence]:
    with open(path, encoding="utf-8") as source:
        values = json.load(source)
    result = []
    for row in values:
        key = dict(row["key"])
        if "action_no" in key:
            key["source_action"] = key.pop("action_no")
        result.append(Evidence(DecisionKey(**key), row["facts"]))
    return result


def _safe_value(field: str, value: Any) -> Any:
    """Only expose bounded, non identifying values in diagnostic exports."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, dict) and value == _MISSING:
        return _MISSING
    if field in {"facing_actor", "seat"} and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10:
        return value
    if field in {"state", "action", "facing_action", "decision"} and isinstance(value, str) and value in {
        "eligible", "excluded", "unknown", "unsupported", "folds", "checks", "calls", "bets", "raises", "present",
    }:
        return value
    return "redacted"


def _safe_field(field: str) -> str:
    allowed = {"decision", "state", "done", "reason", "version", "action", "facing_action",
               "facing_actor", "facing_amount", "to_call", "eligible_actions", "wager_id", "position",
               "duplicate_actual", "duplicate_expected"}
    return field if field in allowed else "other"


def _decision_alias(key: DecisionKey, secret: bytes) -> str:
    identity = (key.room, key.hand, key.variant, key.seat, key.street, key.source_action,
                key.statistic, key.rule_version)
    encoded = json.dumps(identity, separators=(",", ":"), ensure_ascii=True).encode()
    return hmac.new(secret, encoded, hashlib.sha256).hexdigest()[:24]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected", help="Reviewed, redacted JSON evidence")
    parser.add_argument("actual", help="Redacted JSON evidence from one consumer")
    parser.add_argument("--field", action="append", required=True, help="Comparable field for this layer")
    parser.add_argument("--layer", help="Name of the consumer layer being compared")
    parser.add_argument("--hand-order", help="JSON array of room/hand objects in source chronological order")
    parser.add_argument("--details", action="store_true", help="Include redacted diagnostic values")
    parser.add_argument("--redaction-key-file", help="Private file with at least 32 bytes for stable aliases")
    args = parser.parse_args()
    secret = Path(args.redaction_key_file).read_bytes() if args.redaction_key_file else None
    if secret is not None and len(secret) < 32:
        parser.error("redaction key must contain at least 32 bytes")
    hand_order = None
    if args.hand_order:
        with open(args.hand_order, encoding="utf-8") as source:
            hands = json.load(source)
        hand_order = {(hand["room"], hand["hand"]): index for index, hand in enumerate(hands)}
        if len(hand_order) != len(hands):
            raise ValueError("Duplicate hand in source chronology")
    differences = reconcile(
        _load(args.expected), _load(args.actual), fields=args.field, hand_order=hand_order, layer=args.layer
    )
    # Never export hand IDs, player aliases or arbitrary fact values from the CLI.
    aliases = {key: index for index, key in enumerate(sorted({d.key for d in differences}), start=1)}
    safe = []
    for d in differences:
        item = {"decision": _decision_alias(d.key, secret) if secret else aliases[d.key], "field": _safe_field(d.field)}
        if d.layer is not None:
            item["layer"] = d.layer if d.layer in {
                "parser", "Hand", "DerivedStats", "HandsActions", "HandsSituations", "HandsPlayers",
                "HudCache", "PositionsCache", "HUD", "Reports", "Research", "Replayer",
            } else "other"
        if args.details:
            item.update(expected=_safe_value(d.field, d.expected), observed=_safe_value(d.field, d.actual),
                        cause="missing or unexpected decision" if d.field == "decision"
                        else "duplicate decision" if d.field.startswith("duplicate_") else "fact mismatch")
        safe.append(item)
    print(json.dumps(safe, indent=2))
    return int(bool(differences))


if __name__ == "__main__":
    raise SystemExit(main())
