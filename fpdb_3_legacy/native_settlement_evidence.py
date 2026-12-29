"""Read-only native summary capture for the financial reconciliation diagnostic.

Capture one source hand before parsing. These conventions apply only to the
identified cash formats; a balanced total does not verify seat awards.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fpdb_3_legacy.pot_settlement_evidence import Reconciliation, reconcile_hand

_PHENOM_HEADER = re.compile(r"^Phenom Poker Hand #[0-9a-f]{12}: 2-7 Triple Draw Limit \(\$[\d.]+/\$[\d.]+ USD\) - ")
_PHENOM = re.compile(r"^Total pot \$(?P<total>[\d.,]+) \| Rake \$(?P<rake>[\d.,]+)[ \t]*\r?$", re.MULTILINE)
_WINAMAX = re.compile(r"^Total pot (?P<total>[\d.]+)€ \| (?:No rake|Rake (?P<rake>[\d.]+)€)[ \t]*\r?$", re.MULTILINE)


@dataclass(frozen=True)
class NativeSummary:
    status: str
    reason: str
    source: str | None = None
    convention: str | None = None
    declared: int | None = None
    charges: int | None = None
    scale: int = 100


@dataclass(frozen=True)
class NativeCheck:
    summary: NativeSummary
    ledger: Reconciliation | None


@dataclass(frozen=True)
class SeatCheck:
    status: str
    reason: str
    source: str | None
    expected_total: int | None = None
    observed_total: int | None = None
    differences: tuple[tuple[int, int, int], ...] = ()

    @property
    def residual(self) -> int | None:
        if self.expected_total is None or self.observed_total is None:
            return None
        return self.expected_total - self.observed_total


def _source_contributions(hand: Any, scale: int, source: str) -> dict[int, int] | SeatCheck:
    verified = getattr(hand, "_verified_source_seats", {})
    source_seats = getattr(hand, "_source_seats", ())
    if not verified or not source_seats:
        return SeatCheck("insufficient", "missing_source_seats", source)
    observed = {}
    names = set()
    for seat, name, *_ in source_seats:
        if seat in observed:
            reason = "duplicate_seat"
        elif name in names:
            reason = "duplicate_player_name"
        elif verified.get(name) != seat:
            reason = "unverified_seat"
        else:
            reason = None
        if reason:
            return SeatCheck("insufficient", reason, source)
        names.add(name)
        try:
            committed = Decimal(str(hand.pot.committed.get(name, 0)))
            common = Decimal(str(hand.pot.common.get(name, 0)))
            units = (committed + common) * scale
            if not units.is_finite() or units < 0 or units != units.to_integral_value():
                raise ValueError("invalid amount")
        except (ValueError, ArithmeticError):
            return SeatCheck("conflicting", "invalid_amount", source)
        observed[seat] = int(units)
    if any(name not in names and amount for name, amount in (*hand.pot.committed.items(), *hand.pot.common.items())):
        return SeatCheck("insufficient", "unresolved_actor", source)
    return observed


def compare_seat_contributions(
    hand: Any, expected: Mapping[int, int], *, source: str | None, scale: int = 100
) -> SeatCheck:
    """Compare independently recorded net contributions at source seat grain."""
    if not isinstance(scale, int) or isinstance(scale, bool) or scale <= 0:
        raise ValueError("invalid scale")
    if any(
        not isinstance(seat, int)
        or isinstance(seat, bool)
        or not isinstance(amount, int)
        or isinstance(amount, bool)
        or amount < 0
        for seat, amount in expected.items()
    ):
        raise ValueError("invalid source seat amount")
    if not source:
        return SeatCheck("insufficient", "missing_source", source)
    observed = _source_contributions(hand, scale, source)
    if isinstance(observed, SeatCheck):
        return observed
    if set(expected) != set(observed):
        return SeatCheck("insufficient", "unmatched_seat_set", source)
    differences = tuple(
        (seat, expected[seat], observed[seat]) for seat in sorted(expected) if expected[seat] != observed[seat]
    )
    return SeatCheck(
        "conflicting" if differences else "balanced",
        "seat_mismatch" if differences else "seat_contributions_match",
        source,
        sum(expected.values()),
        sum(observed.values()),
        differences,
    )


def _cents(value: str) -> int:
    if not re.fullmatch(r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?", value):
        raise ValueError("invalid native amount")
    amount = Decimal(value.replace(",", "")) * 100
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ValueError("invalid native amount")
    return int(amount)


def capture_native_summary(room: str, text: str) -> NativeSummary:
    """Capture explicitly documented cash summaries without changing the text."""
    formats = {
        "Phenom": ("Phenom 2-7 FL cash", "gross", "Phenom Poker Hand #", _PHENOM),
        "Winamax": ("Winamax cash EUR", "gross_after_charges", "Winamax Poker - CashGame", _WINAMAX),
    }
    if room not in formats:
        return NativeSummary("unsupported", "unsupported_source")
    source, convention, header, pattern = formats[room]
    if not text.startswith(header) or (room == "Phenom" and not _PHENOM_HEADER.match(text)):
        return NativeSummary("unsupported", "unsupported_format", source)
    matches = list(pattern.finditer(text))
    if not matches:
        return NativeSummary("insufficient", "missing_summary", source, convention)
    if len(matches) != 1:
        return NativeSummary("conflicting", "duplicate_summary", source, convention)
    match = matches[0]
    try:
        # "No rake" is an explicit zero; an absent summary never implies zero.
        total = _cents(match["total"])
        rake = _cents(match["rake"] or "0")
    except (ValueError, ArithmeticError):
        return NativeSummary("conflicting", "invalid_amount", source, convention)
    return NativeSummary("captured", "native_summary", source, convention, total, rake)


def reconcile_native_summary(hand: Any, summary: NativeSummary) -> NativeCheck:
    """Compare the parsed ledger with a summary captured before normalization."""
    if summary.status != "captured":
        return NativeCheck(summary, None)
    declared, convention = summary.declared, summary.convention
    if convention == "gross_after_charges":
        # These Winamax summaries include the uncalled excess and exclude
        # the separately reported rake. Keep the original value in summary.
        if declared is None or summary.charges is None:
            return NativeCheck(NativeSummary("insufficient", "missing_summary"), None)
        declared += summary.charges
        convention = "gross"
    ledger = reconcile_hand(
        hand,
        scale=summary.scale,
        charges=summary.charges,
        declared=declared,
        convention=convention,
        source=summary.source,
    )
    return NativeCheck(summary, ledger)
