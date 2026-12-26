"""Headless comparison of independently labelled decisions and consumer evidence.

The caller supplies reviewed expectations and explicitly selects fields supported
by each projection. This module never derives poker legality from production
flags. Player IDs must be redacted seat aliases before exporting findings.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any


class State(StrEnum):
    ELIGIBLE = "eligible"
    EXCLUDED = "excluded"
    UNKNOWN = "unknown"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, order=True)
class DecisionKey:  # pylint: disable=too-many-instance-attributes
    """Source action number is global to the hand, never street-local."""

    room: str
    hand: str
    variant: str
    seat: int
    street: int
    action_no: int
    statistic: str
    rule_version: str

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
    indexed: dict[DecisionKey, Evidence] = {}
    for row in rows:
        if row.key in indexed:
            differences.append(Difference(row.key, "duplicate_" + side, False, True))
            for field in sorted(indexed[row.key].facts.keys() | row.facts.keys()):
                original = indexed[row.key].facts.get(field, _MISSING)
                repeated = row.facts.get(field, _MISSING)
                if type(original) is not type(repeated) or original != repeated:
                    differences.append(Difference(row.key, "duplicate_" + side + "_" + field, original, repeated))
        else:
            indexed[row.key] = row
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
            d.key.variant, d.key.street, d.key.action_no, d.key.seat, d.key.statistic, d.key.rule_version, d.field,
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
    return [Evidence(DecisionKey(**row["key"]), row["facts"]) for row in values]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected", help="Reviewed, redacted JSON evidence")
    parser.add_argument("actual", help="Redacted JSON evidence from one consumer")
    parser.add_argument("--field", action="append", required=True, help="Comparable field for this layer")
    parser.add_argument("--layer", help="Name of the consumer layer being compared")
    parser.add_argument("--hand-order", help="JSON array of room/hand objects in source chronological order")
    args = parser.parse_args()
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
    safe = [
        {"decision": aliases[d.key], "field": d.field, **({"layer": d.layer} if d.layer is not None else {})}
        for d in differences
    ]
    print(json.dumps(safe, indent=2))
    return int(bool(differences))


if __name__ == "__main__":
    raise SystemExit(main())
