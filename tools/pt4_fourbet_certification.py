"""Experimental, identity-first comparison of independently supplied 4Bet+ observations.

No PT4 definition is inferred here. Callers must establish the meaning and
provenance of each input before interpreting differences.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


class Relation(StrEnum):
    """Membership of two observed sets at the requested grain."""

    BOTH = "BOTH"
    LEFT_ONLY = "LEFT_ONLY"
    RIGHT_ONLY = "RIGHT_ONLY"
    NEITHER = "NEITHER"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Flags:
    """An event and opportunity. None represents an unavailable observation."""

    event: bool | None
    opportunity: bool | None

    def __post_init__(self) -> None:
        if any(value is not None and type(value) is not bool for value in (self.event, self.opportunity)):
            raise ValueError("flags must be boolean or null")


@dataclass(frozen=True)
class DecisionObservation:
    """Opaque player-hand and decision keys, with separate source observations."""

    player_hand: str
    decision: str
    native: Flags
    direct: Flags
    cold: Flags
    independent: Flags

    def __post_init__(self) -> None:
        if not self.player_hand or not self.decision or "/" in self.player_hand or "/" in self.decision:
            raise ValueError("nonempty opaque keys required")


def _any_known(values: Iterable[bool | None]) -> bool | None:
    values = tuple(values)
    if True in values:
        return True
    return None if None in values or not values else False


def _union(values: Iterable[Flags]) -> Flags:
    values = tuple(values)
    return Flags(_any_known(v.event for v in values), _any_known(v.opportunity for v in values))


def relation(left: bool | None, right: bool | None) -> Relation:
    """Keep unknown values separate from a negative observation."""
    if left is None or right is None:
        return Relation.UNKNOWN
    if left and right:
        return Relation.BOTH
    if left:
        return Relation.LEFT_ONLY
    if right:
        return Relation.RIGHT_ONLY
    return Relation.NEITHER


def compare(rows: Iterable[DecisionObservation], *, grain: str = "player_hand") -> dict[str, object]:
    """Compare native, FPDB direct/cold union and independent observations.

    The union is an explicitly named FPDB candidate, not a PT4 definition.
    At player-hand grain repeated decisions are reduced with three-valued OR.
    No equality produced by this function certifies a rule or source definition.
    """
    if grain not in ("player_hand", "decision"):
        raise ValueError("unsupported grain")
    groups: dict[tuple[str, ...], list[DecisionObservation]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    for row in rows:
        identity = (row.player_hand, row.decision)
        if identity in seen:
            raise ValueError("duplicate decision identity")
        seen.add(identity)
        groups[identity if grain == "decision" else (row.player_hand,)].append(row)
    result: dict[str, object] = {}
    for key, group in sorted(groups.items()):
        native = _union(row.native for row in group)
        fpdb = _union(flag for row in group for flag in (row.direct, row.cold))
        independent = _union(row.independent for row in group)
        result["/".join(key)] = {
            "native": native,
            "fpdb_direct_cold_union": fpdb,
            "independent": independent,
            "native_vs_fpdb_event": relation(native.event, fpdb.event),
            "native_vs_fpdb_opportunity": relation(native.opportunity, fpdb.opportunity),
            "native_vs_independent_event": relation(native.event, independent.event),
            "native_vs_independent_opportunity": relation(native.opportunity, independent.opportunity),
        }
    return {"grain": grain, "definition_status": "UNVERIFIED", "rows": result}
