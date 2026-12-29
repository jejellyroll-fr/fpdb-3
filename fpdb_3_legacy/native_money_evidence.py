"""Read-only comparisons for explicitly supported native cash hand formats.

Source rows remain separate from the parsed ledger. Unknown charges and refunds
are never promoted to independently documented amounts.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from fpdb_3_legacy.native_settlement_evidence import _cents, capture_native_summary


@dataclass(frozen=True)
class NativeSeat:
    seat: int
    name: str
    bet: int
    award: int
    boards: tuple[int, ...] = ()


@dataclass(frozen=True)
class NativeCharges:
    rake: int
    jackpot: int


@dataclass(frozen=True)
class NativeMoney:
    status: str
    reason: str
    source: str
    seats: tuple[NativeSeat, ...] = ()
    declared_awards: int | None = None
    fees: NativeCharges | None = None
    bet_convention: str = "gross"

    @property
    def charges(self) -> int | None:
        return None if self.fees is None else self.fees.rake + self.fees.jackpot


@dataclass(frozen=True)
class MoneyComparison:
    status: str
    reason: str
    differences: tuple[tuple[int, str, int, int], ...] = ()


def capture_wpn_money(text: str) -> NativeMoney:
    """Capture the WPN cash summary with explicit rake and jackpot entries."""
    source = "WPN cash decimal units"
    lines = text.splitlines()
    if len(lines) < 2 or not lines[0].startswith("Game started at:") or not lines[1].startswith("Game ID:"):
        return NativeMoney("unsupported", "unsupported_format", source)
    summary = capture_native_summary("WinningPoker", text)
    if summary.status == "conflicting" or summary.award_problem:
        reason = summary.award_problem or summary.reason
        status = "insufficient" if reason in {"missing_seat_summary", "ambiguous_seat"} else "conflicting"
        return NativeMoney(status, reason, source)
    seats = re.findall(r"^Seat (\d+): (.+?) \([^\r\n]+\)\.?\r?$", text, re.M)
    rows = re.findall(
        r"^\*?Player (.+?) (?:shows|does not show cards).*?Bets: ([\d.,]+)\. Collects: ([\d.,]+)\.", text, re.M
    )
    summaries = re.findall(r"^Pot: ([\d.,]+)\. Rake ([\d.,]+)\. JP fee (\d[\d,]*(?:\.\d+)?)\.?\r?$", text, re.M)
    if not seats or len(rows) != len(seats) or len(summaries) != 1:
        return NativeMoney("insufficient", "missing_or_ambiguous_rows", source)
    try:
        names = {name: int(seat) for seat, name in seats}
        if len(names) != len(seats) or len(set(names.values())) != len(seats) or len({r[0] for r in rows}) != len(rows):
            return NativeMoney("conflicting", "duplicate_seat", source)
        entries = tuple(NativeSeat(names[name], name, _cents(bet), _cents(award)) for name, bet, award in rows)
        awards, rake, jackpot = map(_cents, summaries[0])
    except (KeyError, ValueError, ArithmeticError):
        return NativeMoney("insufficient", "invalid_native_rows", source)
    if sum(s.award for s in entries) != awards or sum(s.bet for s in entries) != awards + rake + jackpot:
        result = NativeMoney(
            "conflicting", "native_total_mismatch", source, entries, awards, NativeCharges(rake, jackpot)
        )
    else:
        result = NativeMoney("captured", "native_rows", source, entries, awards, NativeCharges(rake, jackpot), "net")
    return result


def _ipoker_seat(player: Any) -> NativeSeat:
    attrs = player.attrib
    boards = sorted(
        (int(match[1]), value) for key, value in attrs.items() if (match := re.fullmatch(r"board(\d+)win", key))
    )
    if [index for index, _ in boards] != list(range(1, len(boards) + 1)):
        raise ValueError("incomplete board numbering")

    def amount(value: str) -> int:
        return _cents(value.removeprefix("€").replace(",", "."))

    award = amount(attrs["win"])
    allocations = tuple(amount(value) for _, value in boards)
    return NativeSeat(int(attrs["seat"]), attrs["name"], amount(attrs["bet"]), award, allocations)


def capture_ipoker_money(text: str) -> NativeMoney:
    """Capture EUR cash XML bets and board awards. Rake is not declared here."""
    source = "iPoker cash EUR"
    try:
        root = ET.fromstring(text)
        if (
            root.tag != "session"
            or root.findtext("./general/currency") != "EUR"
            or root.findtext("./general/mode") != "real"
        ):
            return NativeMoney("unsupported", "unsupported_format", source)
        games = root.findall("./game")
        if len(games) != 1:
            return NativeMoney("insufficient", "ambiguous_game", source)
        players = games[0].findall("./general/players/player")
        if any(p.get("cashout") == "1" for p in players):
            return NativeMoney("unsupported", "cashout_requires_separate_evidence", source)
        entries = tuple(_ipoker_seat(p) for p in players)
    except (ET.ParseError, DefusedXmlException, KeyError, ValueError, ArithmeticError):
        return NativeMoney("insufficient", "invalid_native_rows", source)
    if not entries or len({s.seat for s in entries}) != len(entries) or len({s.name for s in entries}) != len(entries):
        return NativeMoney("insufficient", "ambiguous_seats", source)
    if len({len(s.boards) for s in entries}) != 1:
        return NativeMoney("insufficient", "incomplete_board_rows", source)
    if any(s.boards and sum(s.boards) != s.award for s in entries):
        return NativeMoney("conflicting", "native_board_award_mismatch", source, entries)
    if entries[0].boards and len(entries[0].boards) == 1:
        entries = tuple(replace(s, boards=()) for s in entries)
    return NativeMoney("captured", "native_rows", source, entries, sum(s.award for s in entries))


def _units(value: Any) -> int:
    amount = Decimal(str(value)) * 100
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ValueError("invalid parsed amount")
    return int(amount)


def _seat_differences(
    hand: Any, seat: NativeSeat, convention: str, board_awards: Mapping[str, Sequence[Decimal]] | None
) -> list[tuple[int, str, int, int]] | None:
    name = seat.name
    bet = hand.pot.committed.get(name, 0) + hand.pot.common.get(name, 0)
    if convention == "gross":
        bet += hand.pot.returned.get(name, 0)
    values = [("bet", seat.bet, _units(bet)), ("award", seat.award, _units(hand.collectees.get(name, 0)))]
    if seat.boards:
        if board_awards is None:
            board_awards = getattr(hand, "ipokerBoardAwards", None)
        boards = None if board_awards is None else board_awards.get(name, (Decimal(0),) * len(seat.boards))
        if boards is None or len(boards) != len(seat.boards):
            return None
        values.extend(
            (f"board{i}", expected, _units(actual))
            for i, (expected, actual) in enumerate(zip(seat.boards, boards, strict=True), 1)
        )
    return [(seat.seat, field, expected, actual) for field, expected, actual in values if expected != actual]


def _has_unresolved_actors(hand: Any, names: set[str], board_awards: Mapping[str, Sequence[Decimal]] | None) -> bool:
    mappings = [hand.pot.committed, hand.pot.common, hand.pot.returned, hand.collectees]
    mappings.append(board_awards if board_awards is not None else getattr(hand, "ipokerBoardAwards", None) or {})
    for mapping in mappings:
        for name, value in mapping.items():
            amounts = value if isinstance(value, (tuple, list)) else (value,)
            if name not in names and any(amount != 0 for amount in amounts):
                return True
    return False


def compare_native_money(
    hand: Any, evidence: NativeMoney, *, board_awards: Mapping[str, Sequence[Decimal]] | None = None
) -> MoneyComparison:
    """Compare source bets and awards by seat, preserving missing evidence."""
    error = _invalid_comparison(hand, evidence, board_awards)
    if error is not None:
        return error
    differences: list[tuple[int, str, int, int]] = []
    try:
        for seat in evidence.seats:
            differences_for_seat = _seat_differences(hand, seat, evidence.bet_convention, board_awards)
            if differences_for_seat is None:
                return MoneyComparison("insufficient", "missing_board_awards")
            differences.extend(differences_for_seat)
        if evidence.charges is not None:
            actual = _units(hand.rake)
            if actual != evidence.charges:
                differences.append((0, "charges", evidence.charges, actual))
    except (ValueError, ArithmeticError):
        return MoneyComparison("conflicting", "invalid_parsed_amount")
    if differences:
        return MoneyComparison("conflicting", "native_ledger_mismatch", tuple(differences))
    return MoneyComparison("balanced" if evidence.charges is not None else "totals_balanced", "native_rows_match")


def _invalid_comparison(
    hand: Any, evidence: NativeMoney, board_awards: Mapping[str, Sequence[Decimal]] | None
) -> MoneyComparison | None:
    if evidence.status != "captured":
        return MoneyComparison(evidence.status, evidence.reason)
    players = {seat: name for seat, name, *_ in hand.players}
    if len(players) != len(hand.players) or players != {s.seat: s.name for s in evidence.seats}:
        return MoneyComparison("insufficient", "unresolved_seat")
    if _has_unresolved_actors(hand, set(players.values()), board_awards):
        return MoneyComparison("insufficient", "unresolved_ledger_actor")
    return None
