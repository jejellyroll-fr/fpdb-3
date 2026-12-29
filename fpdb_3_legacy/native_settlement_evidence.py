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
_WPN = re.compile(r"^Pot: (?P<total>[\d.,]+)\. Rake (?P<rake>[\d.,]+)\. JP fee (?P<jp>[\d.,]+)[ \t]*\r?$", re.MULTILINE)
_WPN_HEADER = re.compile(r"^Game started at: [^\r\n]+\r?\nGame ID: \d+ [\d.,]+/[\d.,]+ \(PRR\) [^\r\n]+ \(Omaha HiLow\)\r?$", re.MULTILINE)


@dataclass(frozen=True)
class NativeSummary:
    status: str
    reason: str
    source: str | None = None
    convention: str | None = None
    declared: int | None = None
    charges: int | None = None
    scale: int = 100
    winamax_awards: tuple[tuple[int, str, int], ...] | None = None
    award_problem: str | None = None
    wpn_seats: tuple[tuple[int, str, int, int], ...] | None = None
    winamax_return: tuple[int, str, int] | None = None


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
    component_differences: tuple[tuple[int, int, int, int, int], ...] = ()
    # Seat, expected/observed net bets, expected/observed collections.
    ledger_differences: tuple[tuple[int, int, int, int, int], ...] = ()

    @property
    def residual(self) -> int | None:
        if self.expected_total is None or self.observed_total is None:
            return None
        return self.expected_total - self.observed_total


def _source_components(hand: Any, scale: int, source: str) -> dict[int, tuple[int, int]] | SeatCheck:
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
            units = (committed * scale, common * scale)
            if any(not value.is_finite() or value < 0 or value != value.to_integral_value() for value in units):
                raise ValueError("invalid amount")
        except (ValueError, ArithmeticError):
            return SeatCheck("conflicting", "invalid_amount", source)
        observed[seat] = (int(units[0]), int(units[1]))
    if any(name not in names and amount for name, amount in (*hand.pot.committed.items(), *hand.pot.common.items())):
        return SeatCheck("insufficient", "unresolved_actor", source)
    return observed


def _source_contributions(hand: Any, scale: int, source: str) -> dict[int, int] | SeatCheck:
    components = _source_components(hand, scale, source)
    if isinstance(components, SeatCheck):
        return components
    return {seat: live + common for seat, (live, common) in components.items()}


def compare_forced_seat_contributions(
    hand: Any, expected: Mapping[int, tuple[int, int]], *, source: str | None, scale: int = 100
) -> SeatCheck:
    """Compare live and common money at the end of forced posts, before voluntary actions.

    The caller must capture that boundary and supply independently evidenced
    (live, common) amounts by source seat. Final commitments cannot prove it.
    """
    if not isinstance(scale, int) or isinstance(scale, bool) or scale <= 0:
        raise ValueError("invalid scale")
    if any(
        not isinstance(seat, int) or isinstance(seat, bool)
        or not isinstance(values, tuple) or len(values) != 2
        or any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values)
        for seat, values in expected.items()
    ):
        raise ValueError("invalid source seat amount")
    if not source:
        return SeatCheck("insufficient", "missing_source", source)
    observed = _source_components(hand, scale, source)
    if isinstance(observed, SeatCheck):
        return observed
    if set(expected) != set(observed):
        return SeatCheck("insufficient", "unmatched_seat_set", source)
    differences = tuple(
        (seat, expected[seat][0], observed[seat][0], expected[seat][1], observed[seat][1])
        for seat in sorted(expected) if expected[seat] != observed[seat]
    )
    return SeatCheck(
        "conflicting" if differences else "balanced",
        "forced_seat_mismatch" if differences else "forced_seats_match",
        source,
        sum(sum(values) for values in expected.values()),
        sum(sum(values) for values in observed.values()),
        component_differences=differences,
    )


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
        "WinningPoker": ("WPN PRR Omaha HiLow cash", "net_after_charges", "Game started at:", _WPN),
    }
    if room not in formats:
        return NativeSummary("unsupported", "unsupported_source")
    source, convention, header, pattern = formats[room]
    if (not text.startswith(header) or (room == "Phenom" and not _PHENOM_HEADER.match(text))
            or (room == "WinningPoker" and not _WPN_HEADER.match(text))):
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
        if room == "WinningPoker":
            rake += _cents(match["jp"])
    except (ValueError, ArithmeticError):
        return NativeSummary("conflicting", "invalid_amount", source, convention)
    awards, problem = _winamax_awards(text) if room == "Winamax" else (None, None)
    if awards is not None and sum(amount for _, _, amount in awards) != total:
        problem = "native_award_total_mismatch"
    wpn_seats = None
    if room == "WinningPoker":
        wpn_seats, problem = _wpn_seats(text)
        if wpn_seats is not None and sum(row[3] for row in wpn_seats) != total:
            problem = "native_award_total_mismatch"
    returned = _winamax_terminal_stud_return(text) if room == "Winamax" and awards is not None else None
    return NativeSummary("captured", "native_summary", source, convention, total, rake,
                         winamax_awards=awards, award_problem=problem, wpn_seats=wpn_seats,
                         winamax_return=returned)


def _winamax_terminal_stud_return(text: str) -> tuple[int, str, int] | None:
    """Prove a heads-up seventh-street bet went uncalled from the source lines."""
    header = text.splitlines()[0]
    if "7-Card Stud Hi/Lo fixed limit" not in header:
        return None
    seats = re.findall(r"^Seat (\d+): (.+?) \([\d.]+€\)\r?$", text, re.M)
    if len(seats) != 2 or len({name for _, name in seats}) != 2 or len({seat for seat, _ in seats}) != 2:
        return None
    parts = re.split(r"^\*\*\* 7th STREET \*\*\*\r?$", text, flags=re.M)
    if len(parts) != 2 or re.search(r"^.+? folds\r?$", parts[0], re.M):
        return None
    actions = []
    for line in parts[1].splitlines():
        if " collected " in line:
            break
        if line and not line.startswith("Dealt to "):
            actions.append(line)
    if len(actions) < 2 or any(not line.endswith(" checks") for line in actions[:-2]):
        return None
    bet = re.fullmatch(r"(.+?) bets ([\d.]+)€", actions[-2])
    fold = re.fullmatch(r"(.+?) folds", actions[-1])
    by_name = {name: int(seat) for seat, name in seats}
    if not bet or not fold or bet[1] == fold[1] or {bet[1], fold[1]} != set(by_name):
        return None
    try:
        amount = _cents(bet[2])
    except (ValueError, ArithmeticError):
        return None
    return (by_name[bet[1]], bet[1], amount) if amount else None


def _wpn_seats(text: str) -> tuple[tuple[tuple[int, str, int, int], ...] | None, str | None]:
    """Read explicit WPN seat summaries. Bets are net of uncalled returns."""
    seats = re.findall(r"^Seat (\d+): (.+?) \([\d.,]+\)\.[ \t]*\r?$", text, re.MULTILINE)
    names = {name: int(seat) for seat, name in seats}
    if not seats or len(names) != len(seats) or len(set(names.values())) != len(seats):
        return None, "ambiguous_seat"
    sections = re.split(r"^------ Summary ------[ \t]*\r?$", text, flags=re.MULTILINE)
    if len(sections) != 2:
        return None, "missing_seat_summary"
    summary = sections[1]
    name_pattern = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    pattern = re.compile(
        rf"^\*?Player ({name_pattern}) .*?\.\s*Bets: ([\d.,]+)\. Collects: ([\d.,]+)\. (Wins|Loses): ([\d.,]+)\.[ \t]*\r?$",
        re.MULTILINE,
    )
    rows, problem = _wpn_summary_rows(pattern.findall(summary), names)
    if not problem and len({row[0] for row in rows}) != len(rows):
        problem = "duplicate_seat_summary"
    if not problem and len(re.findall(r"^.*\bBets:", summary, re.MULTILINE)) != len(rows):
        problem = "invalid_seat_summary"
    if not problem and len(rows) != len(seats):
        problem = "missing_seat_summary"
    return (None, problem) if problem else (tuple(rows), None)


def _wpn_summary_rows(matches: list[tuple[str, ...]], names: dict[str, int]) -> tuple[list[tuple[int, str, int, int]], str | None]:
    rows = []
    try:
        for name, bets, collects, outcome, amount in matches:
            bet, collected, reported = _cents(bets), _cents(collects), _cents(amount)
            if (collected - bet if outcome == "Wins" else bet - collected) != reported:
                return [], "native_seat_net_mismatch"
            rows.append((names[name], name, bet, collected))
    except (ValueError, ArithmeticError):
        return [], "invalid_amount"
    return rows, None


def compare_wpn_seats(hand: Any, summary: NativeSummary) -> SeatCheck | None:
    """Compare net commitments and collections against WPN's recorded seat rows."""
    if summary.wpn_seats is None:
        problem = summary.award_problem if summary.convention == "net_after_charges" else None
        status = "insufficient" if problem in {"missing_seat_summary", "ambiguous_seat"} else "conflicting"
        return SeatCheck(status, problem, summary.source) if problem else None
    if summary.award_problem:
        return SeatCheck("conflicting", summary.award_problem, summary.source)
    observed = _source_components(hand, summary.scale, summary.source or "")
    if isinstance(observed, SeatCheck):
        return observed
    expected = {seat: (name, bets, collects) for seat, name, bets, collects in summary.wpn_seats}
    players = {seat: name for seat, name, *_ in hand.players}
    if (len(players) != len(hand.players) or len(set(players.values())) != len(players)
            or set(expected) != set(observed) or any(players.get(seat) != row[0] for seat, row in expected.items())):
        return SeatCheck("insufficient", "unresolved_seat", summary.source)
    differences = []
    try:
        for seat, (name, bets, collects) in sorted(expected.items()):
            actual_bet = sum(observed[seat])
            paid = Decimal(str(hand.collectees.get(name, 0))) * summary.scale
            if not paid.is_finite() or paid < 0 or paid != paid.to_integral_value():
                raise ValueError("invalid amount")
            if (bets, collects) != (actual_bet, int(paid)):
                differences.append((seat, bets, actual_bet, collects, int(paid)))
    except (ValueError, ArithmeticError):
        return SeatCheck("conflicting", "invalid_parsed_amount", summary.source)
    return SeatCheck("conflicting" if differences else "balanced", "seat_ledger_mismatch" if differences else "seat_ledger_match",
                     summary.source, ledger_differences=tuple(differences))


def _winamax_awards(text: str) -> tuple[tuple[tuple[int, str, int], ...] | None, str | None]:
    """Capture gross collection lines without collapsing equal HI/LO payments.

    Only the explicit seat-won summary form is supported. Both representations
    must agree before these rows can be compared with the parsed ledger.
    """
    seats = re.findall(r"^Seat (\d+): (.+?) \([\d.]+€\)[ \t]*\r?$", text, re.MULTILINE)
    collected = re.findall(r"^(.+?) collected ([\d.]+)€ from pot(?:\((?:HI|LO)\))?[ \t]*\r?$", text, re.MULTILINE)
    summary = re.findall(r"^Seat (\d+): (.+?) won ([\d.]+)€[ \t]*\r?$", text, re.MULTILINE)
    winning_lines = re.findall(r"^Seat \d+: .+?\bwon [\d.]+€.*$", text, re.MULTILINE)
    if len(winning_lines) != len(summary) or not seats or not collected or not summary:
        # A partial seat summary cannot be compared with all collections.
        return None, None
    names = {name: int(seat) for seat, name in seats}
    if len(names) != len(seats) or len(set(names.values())) != len(seats):
        return None, "ambiguous_seat"
    try:
        rows = tuple((names[name], name, _cents(amount)) for name, amount in collected)
        by_seat = {seat: name for name, seat in names.items()}
        summaries = []
        for seat, label, amount in summary:
            name = by_seat.get(int(seat))
            if name is None or not re.fullmatch(re.escape(name) + r"(?: \([^()]*\))*", label):
                return None, "invalid_award_rows"
            summaries.append((int(seat), name, _cents(amount)))
    except (KeyError, ValueError, ArithmeticError):
        return None, "invalid_award_rows"
    if sorted(rows) != sorted(summaries):
        return None, "native_award_rows_mismatch"
    return rows, None


def _parsed_award_components(hand: Any, names: set[str], summary: NativeSummary) -> dict[tuple[str, str], int] | SeatCheck:
    """Validate awards and returns individually before combining them."""
    amounts = {}
    for component, values in (("award", hand.collectees), ("return", hand.pot.returned)):
        for name, value in values.items():
            units = Decimal(str(value)) * summary.scale
            if not units.is_finite() or units < 0 or units != units.to_integral_value():
                raise ValueError("invalid amount")
            if name not in names and units:
                return SeatCheck("insufficient", "unresolved_seat", summary.source)
            amounts[component, name] = int(units)
    return amounts


def _compare_winamax_return(amounts: dict[tuple[str, str], int], summary: NativeSummary) -> SeatCheck | None:
    if summary.winamax_return is None:
        return None
    seat, name, expected = summary.winamax_return
    actual = amounts.get(("return", name), 0)
    other_returns = any(component == "return" and actor != name and value
                        for (component, actor), value in amounts.items())
    if actual != expected or other_returns:
        return SeatCheck("conflicting", "native_return_mismatch", summary.source,
                         differences=((seat, expected, actual),))
    return None


def _expected_winamax_awards(players: Mapping[int, str], summary: NativeSummary) -> dict[int, int] | SeatCheck:
    expected: dict[int, int] = {}
    for seat, name, amount in summary.winamax_awards or ():
        if players.get(seat) != name:
            return SeatCheck("insufficient", "unresolved_seat", summary.source)
        expected[seat] = expected.get(seat, 0) + amount
    return expected


def compare_winamax_awards(hand: Any, summary: NativeSummary) -> SeatCheck | None:
    """Compare gross Winamax collections with awards plus returned excess.

    The parser removes uncalled excess from collections. The comparison restores
    that excess for seats appearing in the native collection lines.
    """
    if summary.award_problem:
        status = "insufficient" if summary.award_problem == "ambiguous_seat" else "conflicting"
        return SeatCheck(status, summary.award_problem, summary.source)
    if summary.winamax_awards is None:
        return None
    players = {seat: name for seat, name, *_ in hand.players}
    if len(players) != len(hand.players) or len(set(players.values())) != len(players):
        return SeatCheck("insufficient", "ambiguous_seat", summary.source)
    expected = _expected_winamax_awards(players, summary)
    if isinstance(expected, SeatCheck):
        return expected
    differences = []
    try:
        # Validate each component before adding them. A negative award and an
        # inflated refund must not cancel into an apparently correct gross win.
        amounts = _parsed_award_components(hand, set(players.values()), summary)
        if isinstance(amounts, SeatCheck):
            return amounts
        return_check = _compare_winamax_return(amounts, summary)
        if return_check is not None:
            return return_check
        for seat, name in players.items():
            award = amounts.get(("award", name), 0)
            returned = amounts.get(("return", name), 0) if seat in expected else 0
            parsed_amount = award + returned
            if expected.get(seat, 0) != parsed_amount:
                differences.append((seat, expected.get(seat, 0), parsed_amount))
    except (ValueError, ArithmeticError):
        return SeatCheck("conflicting", "invalid_parsed_amount", summary.source)
    return SeatCheck("conflicting" if differences else "balanced", "seat_award_mismatch" if differences else "seat_awards_match",
                     summary.source, sum(expected.values()), sum(expected.values()) + sum(a - e for _, e, a in differences),
                     tuple(differences))


def reconcile_native_summary(hand: Any, summary: NativeSummary) -> NativeCheck:
    """Compare the parsed ledger with a summary captured before normalization."""
    if summary.status != "captured":
        return NativeCheck(summary, None)
    declared, convention = summary.declared, summary.convention
    if convention == "net_after_charges":
        if declared is None or summary.charges is None:
            return NativeCheck(NativeSummary("insufficient", "missing_summary"), None)
        declared += summary.charges
        convention = "net"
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
