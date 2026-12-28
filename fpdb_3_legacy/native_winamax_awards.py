"""Read-only comparison of explicit Winamax stud award lines.

Each native payment is retained, including repeated amounts for one seat.
This diagnostic does not decide whether a payment represents self-money.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from fpdb_3_legacy.native_settlement_evidence import _cents


@dataclass(frozen=True)
class AwardLine:
    seat: int
    amount: int
    side: str | None


@dataclass(frozen=True)
class WinamaxAwards:
    status: str
    reason: str
    lines: tuple[AwardLine, ...] = ()
    # Names are needed locally for attribution and must not be published.
    seats: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class AwardComparison:
    status: str
    reason: str
    # Seat, source total, parsed total, source line count, parsed line count.
    differences: tuple[tuple[int, int, int, int, int], ...] = ()


def capture_winamax_stud_awards(text: str) -> WinamaxAwards:
    """Capture EUR cash stud HI/LO payments before parser adjustments."""
    if not text.startswith("Winamax Poker - CashGame") or "7-Card Stud Hi/Lo" not in text.splitlines()[0]:
        return WinamaxAwards("unsupported", "unsupported_format")
    seats = tuple((int(n), name) for n, name in re.findall(r"^Seat (\d+): (.+?) \([\d.]+€\)\r?$", text, re.M))
    if not seats or len(dict(seats)) != len(seats) or len({name for _, name in seats}) != len(seats):
        return WinamaxAwards("insufficient", "ambiguous_seats")
    by_name = {name: seat for seat, name in seats}
    raw = re.findall(r"^(.+?) collected ([\d.]+)€ from pot\((HI|LO)\)\r?$", text, re.M)
    summary = re.findall(r"^Seat (\d+): (.+?) won ([\d.]+)€\r?$", text, re.M)
    if not raw or len(raw) != len(summary):
        return WinamaxAwards("insufficient", "missing_award_lines")
    try:
        lines = tuple(AwardLine(by_name[name], _cents(amount), side) for name, amount, side in raw)
        declared = Counter((int(seat), name, _cents(amount)) for seat, name, amount in summary)
    except (KeyError, ValueError, ArithmeticError):
        return WinamaxAwards("insufficient", "invalid_award_lines")
    return _finish_awards(text, lines, seats, raw, declared)


def compare_winamax_stud_awards(hand: Any, evidence: WinamaxAwards) -> AwardComparison:
    """Compare payment multiplicity and amounts without exposing player names."""
    if evidence.status != "captured":
        return AwardComparison(evidence.status, evidence.reason)
    names = {name: seat for seat, name in evidence.seats}
    parsed_seats = {name: seat for seat, name, *_ in hand.players}
    if any(parsed_seats.get(name) != seat for name, seat in names.items()):
        return AwardComparison("insufficient", "unresolved_seat")
    try:
        parsed = Counter((names[name], _cents(str(amount))) for name, amount in hand.collected)
    except (KeyError, ValueError, ArithmeticError):
        return AwardComparison("insufficient", "invalid_parsed_award")
    native = Counter((line.seat, line.amount) for line in evidence.lines)
    if native == parsed:
        return AwardComparison("balanced", "award_lines_match")
    differences = []
    for seat in sorted({s for s, _ in native} | {s for s, _ in parsed}):
        expected = [(amount, count) for (s, amount), count in native.items() if s == seat]
        actual = [(amount, count) for (s, amount), count in parsed.items() if s == seat]
        if Counter(dict(expected)) != Counter(dict(actual)):
            differences.append(
                (
                    seat,
                    sum(a * n for a, n in expected),
                    sum(a * n for a, n in actual),
                    sum(n for _, n in expected),
                    sum(n for _, n in actual),
                )
            )
    return AwardComparison("conflicting", "native_award_mismatch", tuple(differences))


def _finish_awards(
    text: str,
    lines: tuple[AwardLine, ...],
    seats: tuple[tuple[int, str], ...],
    raw: list[tuple[str, str, str]],
    declared: Counter[tuple[int, str, int]],
) -> WinamaxAwards:
    totals = re.findall(r"^Total pot ([\d.]+)€ \| Rake ([\d.]+)€\r?$", text, re.M)
    if len(totals) != 1:
        return WinamaxAwards("insufficient", "missing_or_ambiguous_total")
    try:
        total = _cents(totals[0][0])
        _cents(totals[0][1])
    except (ValueError, ArithmeticError):
        return WinamaxAwards("insufficient", "invalid_native_total")
    if sum(line.amount for line in lines) != total:
        return WinamaxAwards("conflicting", "native_total_mismatch", lines, seats)
    observed = Counter((line.seat, name, line.amount) for line, (name, _, _) in zip(lines, raw, strict=True))
    if declared != observed:
        return WinamaxAwards("conflicting", "native_summary_mismatch", lines, seats)
    return WinamaxAwards("captured", "native_award_lines", lines, seats)
