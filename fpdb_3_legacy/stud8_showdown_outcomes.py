"""Read-only Stud Eight-or-Better showdown outcomes from reconciled pot evidence."""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .pot_settlement_evidence import (
    Payment,
    PotSlice,
    Reconciliation,
    SliceResult,
    classify_slices,
    reconcile_hand,
    reconcile_ledger,
)

if TYPE_CHECKING:
    from .Hand import Hand


@dataclass(frozen=True)
class Stud8SeatOutcome:  # pylint: disable=too-many-instance-attributes
    seat: int
    status: str
    reason: str
    eligible_slices: int
    scoop: bool | None
    high_only: bool | None
    low_only: bool | None
    quartered: bool | None
    scoop_no_low: bool | None


@dataclass(frozen=True)
class Stud8Showdown:
    """Slice provenance and a separate, once-per-seat hand rollup."""

    settlement: Reconciliation
    pots: tuple[PotSlice, ...]
    slices: tuple[SliceResult, ...]
    seats: Mapping[int, Stud8SeatOutcome]


def _seat_outcome(seat: int, slices: Sequence[PotSlice], results: Sequence[SliceResult]) -> Stud8SeatOutcome:
    relevant = [result for pot, result in zip(slices, results, strict=True)
                if seat in pot.eligible and len(pot.eligible) > 1 and pot.net > 0]
    if not relevant:
        return Stud8SeatOutcome(seat, "excluded", "no_contested_pot", 0, None, None, None, None, None)
    if any(result.status != "resolved" for result in relevant):
        return Stud8SeatOutcome(seat, "unknown", "unresolved_slice", len(relevant), None, None, None, None, None)
    outcomes = [result.outcomes[seat] for result in relevant]
    awarded = set(outcomes) - {"no_award"}
    return Stud8SeatOutcome(
        seat, "resolved", "recorded_components", len(relevant),
        all(outcome in {"scoop", "scoop_no_low"} for outcome in outcomes),
        awarded == {"high_only"}, awarded == {"low_only"},
        any(seat in result.quarters for result in relevant),
        all(outcome == "scoop_no_low" for outcome in outcomes),
    )


def _report(pots: Sequence[PotSlice], settlement: Reconciliation) -> Stud8Showdown:
    try:
        results = classify_slices(pots)
    except ValueError:
        results = ()
    if settlement.status != "balanced" or not settlement.seat_checked:
        return Stud8Showdown(settlement, tuple(pots), results, {})
    seats = {seat for pot in pots for seat in pot.eligible}
    return Stud8Showdown(settlement, tuple(pots), results,
                         {seat: _seat_outcome(seat, pots, results) for seat in sorted(seats)})


def stud8_showdown(
    contributions: Sequence[Payment], returns: Sequence[Payment], awards: Sequence[Payment], *,
    pots: Sequence[PotSlice], charges: int | None, external: int = 0,
) -> Stud8Showdown:
    """Classify explicitly evidenced Stud8 awards after ledger reconciliation."""
    settlement = reconcile_ledger(contributions, returns, awards, charges=charges, external=external, pots=pots)
    return _report(pots, settlement)


def stud8_hand_showdown(hand: Hand, *, scale: int, charges: int | None,
                        pots: Sequence[PotSlice]) -> Stud8Showdown:
    """Adapt a parsed hand with independently established Stud8 component evidence."""
    if (getattr(hand, "gametype", {}) or {}).get("category") != "studhilo":
        raise ValueError("Stud8 evidence requires a studhilo hand")
    return _report(pots, reconcile_hand(hand, scale=scale, charges=charges, pots=pots))


@dataclass(frozen=True)
class Stud8Counts:
    opportunities: int
    counts: Mapping[str, int]
    excluded: Mapping[str, int]


def summarize_stud8(rows: Iterable[tuple[Hashable, Stud8Showdown, int]]) -> Stud8Counts:
    """Count one selected seat per hand, with quarters as an overlapping flag.

    Callers supply a stable room/hand identity and resolve player identity
    before grouping. Repeated hands are rejected.
    """
    counts: Counter[str] = Counter(dict.fromkeys(
        ("stud8_scoop", "stud8_high_only", "stud8_low_only", "stud8_quartered", "stud8_scoop_no_low"), 0,
    ))
    excluded: Counter[str] = Counter()
    opportunities = 0
    seen: set[Hashable] = set()
    for hand_id, report, seat in rows:
        if hand_id in seen:
            raise ValueError("duplicate hand in Stud8 summary")
        seen.add(hand_id)
        row = report.seats.get(seat)
        if row is None:
            excluded[report.settlement.reason if report.settlement.status != "balanced" else "seat_missing"] += 1
        elif row.status != "resolved":
            excluded[row.reason] += 1
        else:
            opportunities += 1
            for name, value in (("stud8_scoop", row.scoop), ("stud8_high_only", row.high_only),
                                ("stud8_low_only", row.low_only), ("stud8_quartered", row.quartered),
                                ("stud8_scoop_no_low", row.scoop_no_low)):
                counts[name] += int(bool(value))
    return Stud8Counts(opportunities, dict(counts), dict(excluded))
