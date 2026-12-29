"""Read-only checks of explicit Everest PUSH controls.

Source amounts are checked against the final sweep and documented charges.
PUSH remains a source event; this does not change import policy.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

_NON_MONEY = {"SEAT", "DEALER", "HOLE", "FOLD", "SHOW", "XSHOW", "COMMUNITY", "CHAT", "XBLIND"}


@dataclass(frozen=True)
class PushEvidence:
    status: str
    reason: str
    seats: tuple[tuple[int, str], ...] = ()
    gross: tuple[tuple[int, int], ...] = ()
    push: tuple[tuple[int, int], ...] = ()
    awards: tuple[tuple[int, int], ...] = ()
    charges: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class PushCheck:
    status: str
    reason: str
    differences: tuple[tuple[int, str, int, int], ...] = ()


def _read_events(
    hand: Any, positions: set[int]
) -> tuple[Counter[int], Counter[int], Counter[int], list[tuple[int, int, int]]] | PushEvidence:
    gross: Counter[int] = Counter()
    push: Counter[int] = Counter()
    awards: Counter[int] = Counter()
    sweeps = []
    for event in hand:
        if event.tag in _NON_MONEY:
            continue
        if event.tag == "SWEEP":
            sweeps.append((int(event.text or ""), int(event.attrib["rake"]), int(event.attrib["tax"])))
            continue
        if event.tag not in {"BLIND", "ANTE", "BET", "PUSH", "WIN"}:
            return PushEvidence("unsupported", "unsupported_action")
        position, amount = int(event.attrib["position"]), int(event.attrib["amount"])
        if position not in positions or amount < 0:
            return PushEvidence("conflicting", "invalid_amount_or_seat")
        if event.tag == "PUSH":
            push[position] += amount
        elif event.tag == "WIN":
            awards[position] += amount
        else:
            if event.tag == "BLIND" and int(event.attrib.get("penalty", "0")):
                return PushEvidence("unsupported", "blind_penalty")
            gross[position] += amount
    return gross, push, awards, sweeps


def capture_everest_push(text: str) -> PushEvidence:
    """Capture integer source units without assuming a PUSH is a wager."""
    hands = re.findall(r"<HAND\b.*?</HAND>", text, re.S)
    if len(hands) != 1:
        return PushEvidence("insufficient", "ambiguous_hand")
    try:
        hand = ET.fromstring(hands[0])
        seats = tuple((int(e.attrib["position"]), e.attrib["name"]) for e in hand.findall("SEAT"))
        positions = {seat for seat, _ in seats}
        if not seats or len(positions) != len(seats) or len({name for _, name in seats}) != len(seats):
            return PushEvidence("insufficient", "ambiguous_seats")
        collected = _read_events(hand, positions)
        if isinstance(collected, PushEvidence):
            return collected
        gross, push, awards, sweeps = collected
    except (ET.ParseError, DefusedXmlException, KeyError, ValueError):
        return PushEvidence("insufficient", "invalid_native_xml")
    return _finish_push(seats, gross, push, awards, sweeps)


def _legacy_units(value: Any) -> int:
    # The Everest converter stores source integer units divided by 100,
    # including in its play-money tournament representation.
    amount = Decimal(str(value)) * 100
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ValueError("invalid legacy amount")
    return int(amount)


def compare_everest_push(hand: Any, evidence: PushEvidence) -> PushCheck:
    """Compare gross, returned and awarded units by source position."""
    if evidence.status != "captured":
        return PushCheck(evidence.status, evidence.reason)
    names = {name: seat for seat, name in evidence.seats}
    parsed_seats = {name: int(seat) for seat, name, *_ in hand.players}
    active = {seat for rows in (evidence.gross, evidence.push, evidence.awards) for seat, amount in rows if amount}
    if set(parsed_seats) - set(names) or any(
        parsed_seats.get(name) != seat and (name in parsed_seats or seat in active) for name, seat in names.items()
    ):
        return PushCheck("insufficient", "unresolved_seat")
    try:
        gross = {
            seat: _legacy_units(
                hand.pot.committed.get(name, 0) + hand.pot.common.get(name, 0) + hand.pot.returned.get(name, 0)
            )
            for name, seat in names.items()
        }
        returned = {names[name]: _legacy_units(amount) for name, amount in hand.pot.returned.items()}
        awards = {names[name]: _legacy_units(amount) for name, amount in hand.collectees.items()}
        charges = _legacy_units(hand.rake)
    except (KeyError, ValueError, ArithmeticError):
        return PushCheck("conflicting", "invalid_parsed_amount")
    differences = []
    if charges != sum(evidence.charges):
        differences.append((0, "charges", sum(evidence.charges), charges))
    for field, expected, actual in (
        ("gross", dict(evidence.gross), gross),
        ("push", dict(evidence.push), returned),
        ("award", dict(evidence.awards), awards),
    ):
        for seat in sorted(set(expected) | set(actual)):
            if expected.get(seat, 0) != actual.get(seat, 0):
                differences.append((seat, field, expected.get(seat, 0), actual.get(seat, 0)))
    if differences:
        return PushCheck("conflicting", "native_seat_mismatch", tuple(differences))
    return PushCheck("balanced", "push_control_matches")


def _finish_push(
    seats: tuple[tuple[int, str], ...],
    gross: Counter[int],
    push: Counter[int],
    awards: Counter[int],
    sweeps: list[tuple[int, int, int]],
) -> PushEvidence:
    if not push or not awards or not sweeps:
        return PushEvidence("insufficient", "missing_push_or_award")
    if any(amount > gross[seat] for seat, amount in push.items()):
        return PushEvidence("conflicting", "push_exceeds_contribution")
    total, rake, tax = sweeps[-1]
    if min(total, rake, tax) < 0 or any((r, t) != (rake, tax) for _, r, t in sweeps):
        return PushEvidence("insufficient", "ambiguous_charges")
    if sum(gross.values()) - sum(push.values()) != sum(awards.values()) + rake + tax or total != sum(awards.values()):
        return PushEvidence("conflicting", "native_total_mismatch")
    return PushEvidence(
        "captured",
        "native_push_control",
        seats,
        tuple(gross.items()),
        tuple(push.items()),
        tuple(awards.items()),
        (rake, tax),
    )
