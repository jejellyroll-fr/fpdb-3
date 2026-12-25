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
        if any(value is not None and not isinstance(value, bool) for value in (self.event, self.opportunity)):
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


class RaiseLayer(StrEnum):
    """Candidate FPDB categories, not an assertion of PT4 semantics."""

    DIRECT_FOUR = "DIRECT_4BET"
    COLD_FOUR = "COLD_4BET"
    FIVE = "5BET"
    SIX = "6BET"
    SEVEN_PLUS = "7BET_PLUS"


def candidate_layer_union(layers: dict[RaiseLayer, Flags]) -> Flags:
    """Union explicitly supplied layers, preserving missing-layer uncertainty.

    This candidate projection does not establish that the categories are
    mutually exclusive or that their union equals the native statistic.
    """
    if any(not isinstance(layer, RaiseLayer) for layer in layers):
        raise ValueError("unsupported raise layer")
    unknown = Flags(None, None)
    return _union(layers.get(layer, unknown) for layer in RaiseLayer)


def compare_sources(
    native: dict[str, Flags],
    direct: dict[str, Flags],
    cold: dict[str, Flags],
    independent: dict[str, Flags],
) -> dict[str, object]:
    """Compare separately keyed observations at one explicitly bound grain.

    Missing identities remain unknown, including source-only identities.
    The caller must establish the same cohort, snapshot and key grain for all
    four sources. This function cannot establish that provenance itself.
    """
    sources = {"native": native, "direct": direct, "cold": cold, "independent": independent}
    if any(not key or "/" in key for source in sources.values() for key in source):
        raise ValueError("nonempty opaque keys without slashes required")
    identities = set().union(*(set(source) for source in sources.values()))
    missing = Flags(None, None)
    rows: dict[str, object] = {}
    for key in sorted(identities):
        present = tuple(name for name, source in sources.items() if key in source)
        native_flags = native.get(key, missing)
        fpdb = _union((direct.get(key, missing), cold.get(key, missing)))
        oracle = independent.get(key, missing)
        rows[key] = {
            "sources_present": present,
            "native": native_flags,
            "fpdb_direct_cold_union": fpdb,
            "independent": oracle,
            "native_vs_fpdb_event": relation(native_flags.event, fpdb.event),
            "native_vs_fpdb_opportunity": relation(native_flags.opportunity, fpdb.opportunity),
            "native_vs_independent_event": relation(native_flags.event, oracle.event),
            "native_vs_independent_opportunity": relation(native_flags.opportunity, oracle.opportunity),
        }
    return {"definition_status": "UNVERIFIED", "rows": rows}


def summarize_bidirectional(
    native: dict[str, Flags],
    direct: dict[str, Flags],
    cold: dict[str, Flags],
) -> dict[str, object]:
    """Count both directions on explicitly bound keys, retaining missing rows.

    All three maps must describe the same grain and snapshot. An absent key
    is unmatched, even if another source alone would determine the union.
    Present null flags are unknown. Neither state is a negative observation.
    """
    sources = (native, direct, cold)
    if any(not key or "/" in key for source in sources for key in source):
        raise ValueError("nonempty opaque keys without slashes required")
    identities = set().union(*(set(source) for source in sources))
    counts = {
        field: dict.fromkeys(("BOTH", "PT4_ONLY", "FPDB_ONLY", "NEITHER", "UNKNOWN", "UNMATCHED"), 0)
        for field in ("event", "opportunity")
    }
    overlaps = {"event": 0, "opportunity": 0}
    for key in identities:
        for field in counts:
            direct_flag = getattr(direct.get(key), field, None)
            cold_flag = getattr(cold.get(key), field, None)
            if direct_flag is True and cold_flag is True:
                overlaps[field] += 1
            if any(key not in source for source in sources):
                counts[field]["UNMATCHED"] += 1
                continue
            native_flag = getattr(native[key], field)
            union = _any_known((direct_flag, cold_flag))
            state = relation(native_flag, union)
            label = {
                Relation.BOTH: "BOTH",
                Relation.LEFT_ONLY: "PT4_ONLY",
                Relation.RIGHT_ONLY: "FPDB_ONLY",
                Relation.NEITHER: "NEITHER",
                Relation.UNKNOWN: "UNKNOWN",
            }[state]
            counts[field][label] += 1
    return {
        "definition_status": "UNVERIFIED",
        "identity_count": len(identities),
        "native_vs_direct_cold_union": counts,
        "direct_cold_overlap": overlaps,
    }
