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


@dataclass(frozen=True)
class StudFoldReconciliation:  # pylint: disable=too-many-instance-attributes
    """Source evidence and economic totals for a proven heads-up final fold."""

    status: str
    reason: str
    lines: tuple[AwardLine, ...] = ()
    gross: int | None = None
    returned: int | None = None
    contested: int | None = None
    rake: int | None = None
    net: int | None = None
    winner_seat: int | None = None
    # Native labels alone do not allocate the uncalled wager to a component.
    components: None = None
    seat_gross: tuple[tuple[int, int], ...] = ()


def _fold_street(
    lines: list[str], names: dict[str, int],
) -> list[tuple[str, str, int]] | None:
    actions = []
    for line in lines:
        if not line:
            continue
        if any(re.fullmatch(rf"Dealt to {re.escape(name)}(?: \[[^\]]+\])+", line) for name in names):
            continue
        for name in names:
            match = re.fullmatch(
                rf"{re.escape(name)} (brings in|calls|bets) ([\d.]+)€|"
                rf"{re.escape(name)} (checks|folds)", line,
            )
            if match:
                try:
                    actions.append((name, match[1] or match[3], _cents(match[2]) if match[2] else 0))
                except (ValueError, ArithmeticError):
                    return None
                break
        else:
            return None
    return actions


class _FoldEvidenceError(ValueError):
    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


def _source_antes(lines: list[str], names: dict[str, int]) -> dict[str, int]:
    antes: dict[str, int] = {}
    for line in filter(None, lines):
        for name in names:
            match = re.fullmatch(rf"{re.escape(name)} posts ante ([\d.]+)€", line)
            if match and name not in antes:
                try:
                    antes[name] = _cents(match[1])
                except (ValueError, ArithmeticError) as exc:
                    raise _FoldEvidenceError("insufficient", "invalid_ante") from exc
                break
        else:
            raise _FoldEvidenceError("insufficient", "ambiguous_antes")
    if len(antes) != 2 or not all(antes.values()):
        raise _FoldEvidenceError("insufficient", "missing_antes")
    return antes


def _source_streets(text: str, names: dict[str, int]) -> tuple[dict[str, int], list[list[tuple[str, str, int]]]]:
    lines = text.splitlines()
    markers = ["*** ANTE/BLINDS ***", "*** 3rd STREET ***", "*** 4th STREET ***",
               "*** 5th STREET ***", "*** 6th STREET ***", "*** 7th STREET ***", "*** SUMMARY ***"]
    if any(lines.count(marker) != 1 for marker in markers):
        raise _FoldEvidenceError("insufficient", "missing_street")
    positions = [lines.index(marker) for marker in markers]
    if positions != sorted(positions) or len(names) != 2:
        raise _FoldEvidenceError("insufficient", "unsupported_sequence")
    antes = _source_antes(lines[positions[0] + 1:positions[1]], names)
    streets = []
    for start, end in zip(positions[1:6], positions[2:7], strict=True):
        block = lines[start + 1:end]
        if end == positions[6]:
            first = next((i for i, line in enumerate(block) if " collected " in line), None)
            if first is None or any(line and " collected " not in line for line in block[first:]):
                raise _FoldEvidenceError("insufficient", "unexpected_settlement")
            block = block[:first]
        actions = _fold_street(block, names)
        if actions is None:
            raise _FoldEvidenceError("insufficient", "unrecognized_action")
        streets.append(actions)
    return antes, streets


def _matched_street(actions: list[tuple[str, str, int]], third: bool) -> int:
    kinds = [action for _, action, _ in actions]
    allowed = (["brings in", "calls"],) if third else (
        ["checks", "checks"], ["bets", "calls"], ["checks", "bets", "calls"],
    )
    if kinds not in allowed:
        raise _FoldEvidenceError("insufficient", "unsupported_betting")
    if len({name for name, _, _ in actions}) != 2 or (
        len(actions) == 3 and actions[0][0] != actions[2][0]
    ):
        raise _FoldEvidenceError("conflicting", "action_actor_mismatch")
    wager = [amount for _, kind, amount in actions if kind in {"brings in", "bets", "calls"}]
    if wager and (len(wager) != 2 or wager[0] <= 0 or wager[0] != wager[1]):
        raise _FoldEvidenceError("conflicting", "unmatched_prior_street")
    return sum(wager)


def _final_fold(actions: list[tuple[str, str, int]]) -> tuple[str, int]:
    if [kind for _, kind, _ in actions] not in (["bets", "folds"], ["checks", "bets", "folds"]):
        raise _FoldEvidenceError("insufficient", "final_fold_unproven")
    bettor, _, returned = actions[-2]
    folder = actions[-1][0]
    if returned <= 0 or bettor == folder or (len(actions) == 3 and actions[0][0] != folder):
        raise _FoldEvidenceError("conflicting", "final_actor_mismatch")
    return bettor, returned


def reconcile_winamax_stud_fold(text: str) -> StudFoldReconciliation:  # pylint: disable=too-many-return-statements
    """Reconcile a narrow heads-up final fold without allocating native sides."""
    evidence = capture_winamax_stud_awards(text)
    if evidence.status != "captured":
        return StudFoldReconciliation(evidence.status, evidence.reason, evidence.lines)
    names = {name: seat for seat, name in evidence.seats}
    try:
        contributions, streets = _source_streets(text, names)
        for index, actions in enumerate(streets[:4]):
            _matched_street(actions, index == 0)
            for name, kind, amount in actions:
                if kind in {"brings in", "bets", "calls"}:
                    contributions[name] += amount
        bettor, returned = _final_fold(streets[4])
        contributions[bettor] += returned
    except _FoldEvidenceError as exc:
        return StudFoldReconciliation(exc.status, exc.reason, evidence.lines)
    winner = names[bettor]
    gross = sum(contributions.values())
    if any(line.seat != winner for line in evidence.lines) or {line.side for line in evidence.lines} != {"HI", "LO"}:
        return StudFoldReconciliation("conflicting", "award_recipient_mismatch", evidence.lines)
    totals = re.findall(r"^Total pot ([\d.]+)€ \| Rake ([\d.]+)€\r?$", text, re.M)
    if len(totals) != 1:
        return StudFoldReconciliation("insufficient", "missing_total", evidence.lines)
    try:
        native_total, rake = (_cents(value) for value in totals[0])
    except (ValueError, ArithmeticError):
        return StudFoldReconciliation("insufficient", "invalid_total", evidence.lines)
    if gross != native_total + rake or returned > native_total:
        return StudFoldReconciliation("conflicting", "ledger_mismatch", evidence.lines)
    return StudFoldReconciliation(
        "reconciled_unknown_components", "final_uncalled_fold", evidence.lines,
        gross, returned, gross - returned, rake, native_total - returned, winner,
        seat_gross=tuple(sorted((names[name], amount) for name, amount in contributions.items())),
    )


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
    if len({(line.seat, line.side) for line in lines}) != len(lines):
        return WinamaxAwards("conflicting", "duplicate_native_side", lines, seats)
    observed = Counter((line.seat, name, line.amount) for line, (name, _, _) in zip(lines, raw, strict=True))
    if declared != observed:
        return WinamaxAwards("conflicting", "native_summary_mismatch", lines, seats)
    return WinamaxAwards("captured", "native_award_lines", lines, seats)
