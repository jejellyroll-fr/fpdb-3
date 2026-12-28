"""Read-only chip reconciliation for evidenced PokerStars NLHE tournaments.

Tournament entry fees, prizes and rebuys are outside the hand ledger.
Source award lines are retained even when a parser aggregates them.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fpdb_3_legacy.pot_settlement_evidence import Reconciliation, reconcile_hand

_HEADER = re.compile(r"^PokerStars Hand #\d+: Tournament #\d+, .*\bHold'em No Limit\b")
_SEAT = re.compile(r"^Seat (\d+): (.+?) \((\d+) in chips\)\r?$", re.M)
_AWARD = re.compile(r"^(.+?) collected (\d+) from (pot|main pot|side pot(?:-\d+)?)\r?$", re.M)
_RETURN = re.compile(r"^Uncalled bet \((\d+)\) returned to (.+?)\r?$", re.M)
_TOTAL = re.compile(r"^Total pot (\d+)(.*?) \| Rake (\d+)\r?$", re.M)
_LAYER = re.compile(r"(?:Main|Side) pot (\d+)\.")


@dataclass(frozen=True)
class ChipEvidence:
    status: str
    reason: str
    total: int | None = None
    rake: int | None = None
    seats: tuple[tuple[int, str], ...] = ()
    awards: tuple[tuple[str, int, str], ...] = ()
    returns: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class ChipCheck:
    status: str
    reason: str
    ledger: Reconciliation | None = None
    # Seat, source amount, parsed amount. No player names in the result.
    differences: tuple[tuple[int, int, int], ...] = ()


def capture_stars_tournament_chips(text: str) -> ChipEvidence:
    """Capture explicit integer chip amounts without reading the buy-in."""
    text = text.removeprefix("\ufeff")
    if not _HEADER.match(text) or len(re.findall(r"^PokerStars Hand #", text, re.M)) != 1:
        return ChipEvidence("unsupported", "unsupported_format")
    seats = tuple((int(seat), name) for seat, name, _ in _SEAT.findall(text))
    totals = _TOTAL.findall(text)
    if not seats or len(totals) != 1 or len(dict(seats)) != len(seats) or len({n for _, n in seats}) != len(seats):
        return ChipEvidence("insufficient", "missing_or_ambiguous_source")
    total, layers, rake = totals[0]
    layer_values = _LAYER.findall(layers)
    if layers.strip() and not re.fullmatch(r"(?:\s+(?:Main|Side) pot \d+\.)+\s*", layers):
        return ChipEvidence("insufficient", "unknown_pot_summary")
    if layer_values and sum(map(int, layer_values)) != int(total):
        return ChipEvidence("conflicting", "native_pot_layers_mismatch")
    if text.count("*** SUMMARY ***") != 1:
        return ChipEvidence("insufficient", "missing_or_ambiguous_source")
    actions = text.split("*** SUMMARY ***", 1)[0]
    if len(re.findall(r"^.+? collected ", actions, re.M)) != len(_AWARD.findall(actions)):
        return ChipEvidence("insufficient", "unrecognized_award_line")
    if len(re.findall(r"^Uncalled bet ", actions, re.M)) != len(_RETURN.findall(actions)):
        return ChipEvidence("insufficient", "unrecognized_return_line")
    awards = tuple((name, int(amount), pot) for name, amount, pot in _AWARD.findall(actions))
    returns = tuple((name, int(amount)) for amount, name in _RETURN.findall(actions))
    names = {name for _, name in seats}
    if not awards or any(name not in names for name, *_ in (*awards, *returns)):
        return ChipEvidence("insufficient", "unresolved_payment")
    if sum(amount for _, amount, _ in awards) + int(rake) != int(total):
        return ChipEvidence("conflicting", "native_awards_mismatch")
    return ChipEvidence("captured", "native_chip_lines", int(total), int(rake), seats, awards, returns)


def _parsed_amount(value: Any) -> int:
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ValueError("invalid chip amount")
    return int(amount)


def _amounts(rows: Any) -> Counter[str]:
    result: Counter[str] = Counter()
    for name, amount in rows:
        result[name] += _parsed_amount(amount)
    return +result


def compare_stars_tournament_chips(hand: Any, evidence: ChipEvidence) -> ChipCheck:
    """Check native awards and returns by seat and the existing parsed ledger."""
    if evidence.status != "captured":
        return ChipCheck(evidence.status, evidence.reason)
    if hand.gametype.get("type") != "tour":
        return ChipCheck("unsupported", "not_tournament")
    seats = {name: seat for seat, name in evidence.seats}
    parsed_seats = {name: seat for seat, name, *_ in hand.players}
    if any(parsed_seats.get(name) != seat for name, seat in seats.items()):
        return ChipCheck("insufficient", "unresolved_seat")
    try:
        native = _amounts((name, amount) for name, amount, _ in evidence.awards)
        parsed = _amounts(hand.collected)
        native_returns = _amounts(evidence.returns)
        parsed_returns = _amounts(hand.pot.returned.items())
        ledger = reconcile_hand(
            hand,
            scale=1,
            charges=evidence.rake,
            declared=evidence.total,
            convention="net",
            source="PokerStars tournament chips",
        )
    except (ValueError, ArithmeticError):
        return ChipCheck("conflicting", "invalid_parsed_chips")
    differences = tuple(
        (seats[name], native[name], parsed[name])
        for name in sorted(set(native) | set(parsed))
        if name in seats and native[name] != parsed[name]
    )
    if set(parsed) - set(seats):
        return ChipCheck("insufficient", "unresolved_seat", ledger)
    if differences:
        return ChipCheck("conflicting", "seat_award_mismatch", ledger, differences)
    if native_returns != parsed_returns:
        return ChipCheck("conflicting", "seat_return_mismatch", ledger)
    if ledger.status not in {"balanced", "totals_balanced"}:
        return ChipCheck(ledger.status, ledger.reason, ledger)
    return ChipCheck("totals_balanced", "native_awards_and_returns_match", ledger)


def compare_stars_stored_pots(evidence: ChipEvidence, rows: list[tuple[int, int, int]]) -> ChipCheck:
    """Compare stored (pot ID, seat, collected chips) with explicit source layers.

    Callers must convert database minor units to whole tournament chips first.
    This checks award allocation only, not inferred pot eligibility.
    """
    if evidence.status != "captured":
        return ChipCheck(evidence.status, evidence.reason)
    if not rows:
        return ChipCheck("insufficient", "missing_stored_pot_rows")
    seats = {name: seat for seat, name in evidence.seats}
    expected: Counter[tuple[int, int]] = Counter()
    for name, amount, label in evidence.awards:
        if label in {"pot", "main pot"}:
            pot = 0
        elif label == "side pot":
            labels = {p for _, _, p in evidence.awards if p.startswith("side pot")}
            if len(labels) != 1:
                return ChipCheck("insufficient", "ambiguous_pot_identity")
            pot = 1
        else:
            pot = int(label.removeprefix("side pot-"))
        expected[pot, seats[name]] += amount
    actual: Counter[tuple[int, int]] = Counter()
    for pot, seat, amount in rows:
        if min(pot, seat, amount) < 0:
            return ChipCheck("conflicting", "invalid_stored_pot")
        actual[pot, seat] += amount
    if actual != expected:
        return ChipCheck("conflicting", "stored_pot_award_mismatch")
    return ChipCheck("balanced", "stored_pot_awards_match")
