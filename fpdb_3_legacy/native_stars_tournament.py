"""Read-only chip reconciliation for evidenced PokerStars tournaments.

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

_HEADER = re.compile(
    r"^PokerStars (?:Hand|Game) #\d+: Tournament #\d+, "
    r".*\b(?:Hold'em No Limit|Badugi Limit|Single Draw 2-7 Lowball No Limit)\b"
)
_SEAT = re.compile(r"^Seat (\d+): (.+?) \((\d+) in chips(?:, [$€£][\d,.]+ bounty)?\)(?: is sitting out)?\r?$", re.M)
_AWARD = re.compile(r"^(.+?) collected (\d+) from (pot|main pot|side pot(?:-\d+)?)\r?$", re.M)
_RETURN = re.compile(r"^Uncalled bet \((\d+)\) returned to (.+?)\r?$", re.M)
_TOTAL = re.compile(r"^Total pot (\d+)(.*?) \| Rake (\d+)\r?$", re.M)
_LAYER = re.compile(r"(Main pot|Side pot(?:-\d+)?) (\d+)\.")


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
    """Capture source chips, rejecting invalid numeric fields safely."""
    try:
        return _capture_stars_tournament_chips(text)
    except (ValueError, OverflowError):
        return ChipEvidence("insufficient", "invalid_numeric_field")


def _capture_stars_tournament_chips(text: str) -> ChipEvidence:
    """Capture explicit integer chip amounts without reading the buy-in."""
    text = text.removeprefix("\ufeff")
    if not _single_supported_hand(text):
        return ChipEvidence("unsupported", "unsupported_format")
    seats = _source_seats(text)
    if isinstance(seats, ChipEvidence):
        return seats
    totals = _TOTAL.findall(text)
    if not seats or len(totals) != 1 or len(dict(seats)) != len(seats) or len({n for _, n in seats}) != len(seats):
        return ChipEvidence("insufficient", "missing_or_ambiguous_source")
    total, layers, rake = totals[0]
    declared_layers = _declared_layers(layers, int(total))
    if isinstance(declared_layers, ChipEvidence):
        return declared_layers
    actions = _validated_actions(text)
    if isinstance(actions, ChipEvidence):
        return actions
    awards = tuple((name, int(amount), pot) for name, amount, pot in _AWARD.findall(actions))
    returns = tuple((name, int(amount)) for amount, name in _RETURN.findall(actions))
    return _finish_capture(int(total), int(rake), seats, awards, returns, declared_layers)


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
    error = _comparison_input_error(hand, evidence)
    if error is not None:
        return error
    seats = {name: seat for seat, name in evidence.seats}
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
    return _ledger_check(ledger)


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
        if (
            any(not isinstance(value, int) or isinstance(value, bool) for value in (pot, seat, amount))
            or pot < 0
            or seat <= 0
            or amount <= 0
        ):
            return ChipCheck("conflicting", "invalid_stored_pot")
        actual[pot, seat] += amount
    if actual != expected:
        return ChipCheck("conflicting", "stored_pot_award_mismatch")
    return ChipCheck("balanced", "stored_pot_awards_match")


def _eligible_tournament_awards(hand: Any) -> bool:
    return (
        hand.sitename.split(".", 1)[0] == "PokerStars"
        and hand.gametype.get("type") == "tour"
        and hand.gametype.get("category") == "holdem"
        and not hand.runItTimes
        and not hand.cashedOut
        and not hand.rake
        and bool(getattr(hand, "handText", None))
    )


def stars_tournament_pot_awards(hand: Any) -> list[tuple[int, str, int]]:
    """Return evidenced multi-pot awards for zero-rake, single-board tournaments.

    Each returned amount is in whole chips. An empty result leaves the usual
    pot calculation in charge when the source or parsed attribution is unclear.
    """
    if not _eligible_tournament_awards(hand):
        return []
    evidence = capture_stars_tournament_chips(hand.handText)
    if (evidence.status != "captured" or evidence.rake != 0
            or compare_stars_tournament_chips(hand, evidence).status != "totals_balanced"):
        return []
    labels = {label for _, _, label in evidence.awards}
    if "pot" in labels or "side pot" in labels and "side pot-1" in labels:
        return []
    awards: Counter[tuple[int, str]] = Counter()
    for name, amount, label in evidence.awards:
        pot = 0 if label == "main pot" else 1 if label == "side pot" else int(label.removeprefix("side pot-"))
        if amount <= 0 or name not in hand.playerIds:
            return []
        awards[pot, name] += amount
    if len({pot for pot, _ in awards}) < 2:
        return []
    return [(pot, name, amount) for (pot, name), amount in sorted(awards.items())]


@dataclass(frozen=True)
class PotRestore:
    status: str
    reason: str
    rows: list[list]


def _stored_layer_error(row: tuple, expected: dict, keys: set) -> PotRestore | None:
    pot_id, board_id, hi_lo, player_id, pot, collected, rake, name = row
    numbers = (pot_id, board_id, player_id, pot, collected, rake)
    if any(not isinstance(value, int) or isinstance(value, bool) for value in numbers):
        return PotRestore("conflicting", "invalid_row", [])
    if pot_id < 0 or board_id != 0 or hi_lo != "h" or player_id <= 0:
        return PotRestore("unsupported", "unsupported_layer", [])
    if pot <= 0 or pot != collected or rake != 0:
        return PotRestore("conflicting", "total_mismatch", [])
    if name not in expected:
        return PotRestore("insufficient", "missing_collectee", [])
    if (pot_id, player_id) in keys:
        return PotRestore("conflicting", "duplicate_row", [])
    return None


def restore_stars_tournament_pot_rows(hand: Any, rows: tuple) -> PotRestore:
    """Restore stored zero-rake layers when they still match the loaded awards.

    These are database rows, not independent evidence of the original history.
    Never infer a missing layer from aggregate winnings or revealed cards.
    """
    if hand.runItTimes or hand.cashedOut or hand.rake:
        return PotRestore("unsupported", "unsupported_hand", [])
    if not rows or not hand.collectees:
        return PotRestore("insufficient", "missing_collectee" if not hand.collectees else "missing_rows", [])
    expected = {name: Decimal(str(amount)) * 100 for name, amount in hand.collectees.items()}
    observed: Counter[str] = Counter()
    keys: set[tuple[int, int]] = set()
    restored = []
    for pot_id, board_id, hi_lo, player_id, pot, collected, rake, name in rows:
        error = _stored_layer_error((pot_id, board_id, hi_lo, player_id, pot, collected, rake, name), expected, keys)
        if error is not None:
            return error
        keys.add((pot_id, player_id))
        observed[name] += collected
        restored.append([None, pot_id, board_id, hi_lo, player_id, pot, collected, rake])
    if len({row[1] for row in restored}) < 2:
        return PotRestore("insufficient", "missing_layers", [])
    if dict(observed) != expected:
        return PotRestore("conflicting", "total_mismatch", [])
    return PotRestore("balanced", "stored_awards_match", restored)


def _declared_layers(layers: str, total: int) -> tuple[tuple[int, int], ...] | ChipEvidence:
    if layers.strip() and not re.fullmatch(r"(?:\s+(?:Main pot|Side pot(?:-\d+)?) \d+\.)+\s*", layers):
        return ChipEvidence("insufficient", "unknown_pot_summary")
    declared_layers = tuple(
        (0 if label == "Main pot" else 1 if label == "Side pot" else int(label.removeprefix("Side pot-")), int(amount))
        for label, amount in _LAYER.findall(layers)
    )
    if len(dict(declared_layers)) != len(declared_layers):
        return ChipEvidence("insufficient", "ambiguous_pot_layers")
    if declared_layers and sum(amount for _, amount in declared_layers) != total:
        return ChipEvidence("conflicting", "native_pot_layers_mismatch")
    return declared_layers


def _check_layer_awards(
    declared_layers: tuple[tuple[int, int], ...], awards: tuple[tuple[str, int, str], ...], rake: int
) -> ChipEvidence | None:
    if declared_layers:
        if rake:
            return ChipEvidence("insufficient", "unallocated_layer_rake")
        observed_layers: Counter[int] = Counter()
        for _, amount, label in awards:
            if label == "main pot":
                pot = 0
            elif label == "side pot":
                pot = 1
            elif label.startswith("side pot-"):
                pot = int(label.removeprefix("side pot-"))
            else:
                return ChipEvidence("insufficient", "ambiguous_pot_identity")
            observed_layers[pot] += amount
        if dict(observed_layers) != dict(declared_layers):
            return ChipEvidence("conflicting", "native_layer_awards_mismatch")
    elif any(label != "pot" for _, _, label in awards):
        return ChipEvidence("insufficient", "missing_pot_layers")
    return None


def _single_supported_hand(text: str) -> bool:
    return bool(_HEADER.match(text)) and len(re.findall(r"^PokerStars (?:Hand|Game) #", text, re.M)) == 1


def _source_seats(text: str) -> tuple[tuple[int, str], ...] | ChipEvidence:
    seats = tuple((int(seat), name) for seat, name, _ in _SEAT.findall(text))
    source_seats = re.findall(r"^Seat \d+: ", text.split("*** SUMMARY ***", 1)[0], re.M)
    if len(source_seats) != len(seats):
        return ChipEvidence("insufficient", "unrecognized_seat_line")
    return seats


def _validated_actions(text: str) -> str | ChipEvidence:
    if text.count("*** SUMMARY ***") != 1:
        return ChipEvidence("insufficient", "missing_or_ambiguous_source")
    actions = text.split("*** SUMMARY ***", 1)[0]
    if len(re.findall(r"^.+? collected ", actions, re.M)) != len(_AWARD.findall(actions)):
        return ChipEvidence("insufficient", "unrecognized_award_line")
    if len(re.findall(r"^Uncalled bet ", actions, re.M)) != len(_RETURN.findall(actions)):
        return ChipEvidence("insufficient", "unrecognized_return_line")
    return actions


def _finish_capture(
    total: int,
    rake: int,
    seats: tuple[tuple[int, str], ...],
    awards: tuple[tuple[str, int, str], ...],
    returns: tuple[tuple[str, int], ...],
    declared_layers: tuple[tuple[int, int], ...],
) -> ChipEvidence:
    names = {name for _, name in seats}
    if not awards or any(name not in names for name, *_ in (*awards, *returns)):
        return ChipEvidence("insufficient", "unresolved_payment")
    if sum(amount for _, amount, _ in awards) + rake != total:
        return ChipEvidence("conflicting", "native_awards_mismatch")
    layer_error = _check_layer_awards(declared_layers, awards, rake)
    if layer_error is not None:
        return layer_error
    return ChipEvidence("captured", "native_chip_lines", total, rake, seats, awards, returns)


def _comparison_input_error(hand: Any, evidence: ChipEvidence) -> ChipCheck | None:
    if evidence.status != "captured":
        return ChipCheck(evidence.status, evidence.reason)
    if hand.gametype.get("type") != "tour":
        return ChipCheck("unsupported", "not_tournament")
    seats = {name: seat for seat, name in evidence.seats}
    parsed_seats = {name: seat for seat, name, *_ in hand.players}
    if any(parsed_seats.get(name) != seat for name, seat in seats.items()):
        return ChipCheck("insufficient", "unresolved_seat")
    return None


def _ledger_check(ledger: Reconciliation) -> ChipCheck:
    if ledger.status not in {"balanced", "totals_balanced"}:
        return ChipCheck(ledger.status, ledger.reason, ledger)
    return ChipCheck("totals_balanced", "native_awards_and_returns_match", ledger)
