"""Check the WPN PRR Omaha HiLow native summary independently of parsing."""

import re
from decimal import Decimal

from test_fpdb3_parser_regressions import Winning, parse
from test_wpn_disconnect_1747 import SOURCE

from fpdb_3_legacy.financial_diagnostic import diagnose_financial_hand
from fpdb_3_legacy.native_money_evidence import capture_wpn_money
from fpdb_3_legacy.native_settlement_evidence import (
    capture_native_summary,
    compare_wpn_seats,
    reconcile_native_summary,
)


def test_wpn_native_totals_and_seats_detect_balanced_shift():
    source = SOURCE.read_text(encoding="utf-8")
    summary = capture_native_summary("WinningPoker", source)
    assert (summary.status, summary.declared, summary.charges) == ("captured", 47700, 300)
    assert summary.award_problem is None
    hand = parse(Winning, source)
    ledger = reconcile_native_summary(hand, summary).ledger
    assert ledger.status == "totals_balanced", ledger
    assert (ledger.amounts.gross, ledger.amounts.returned, ledger.amounts.paid) == (48000, 0, 47700)
    assert compare_wpn_seats(hand, summary).status == "balanced"
    hand.collectees["Player0"] -= Decimal(".01")
    hand.collectees["Player1"] += Decimal(".01")
    assert reconcile_native_summary(hand, summary).ledger.status == "totals_balanced"
    check = compare_wpn_seats(hand, summary)
    assert check.reason == "seat_ledger_mismatch"
    assert check.ledger_differences == ((2, 8000, 8000, 19850, 19849), (3, 12000, 12000, 23850, 23851))


def test_wpn_seat_check_rejects_unattributed_and_invalid_payments():
    source = SOURCE.read_text(encoding="utf-8")
    summary = capture_native_summary("WinningPoker", source)
    hand = parse(Winning, source)
    hand.collectees["Unmapped"] = Decimal("0.01")
    check = compare_wpn_seats(hand, summary)
    assert (check.status, check.reason) == ("insufficient", "unresolved_seat")
    del hand.collectees["Unmapped"]
    hand.collectees["Player0"] = Decimal("198.501")
    check = compare_wpn_seats(hand, summary)
    assert (check.status, check.reason) == ("conflicting", "invalid_parsed_amount")


def test_wpn_missing_conflicting_and_unsupported_evidence():
    source = SOURCE.read_text(encoding="utf-8")
    missing = source.replace("Bets: 80. Collects: 198.50. Wins: 118.50.", "Bets: 80.")
    summary = capture_native_summary("WinningPoker", missing)
    assert compare_wpn_seats(None, summary).reason == "invalid_seat_summary"
    absent = source.replace("*Player Player0 shows: Flush, 7 high [4h 4s Ks 6h]. Bets: 80. Collects: 198.50. Wins: 118.50.\n", "")
    assert compare_wpn_seats(None, capture_native_summary("WinningPoker", absent)).reason == "missing_seat_summary"
    conflict = source.replace("Wins: 118.50.", "Wins: 118.49.", 1)
    assert capture_native_summary("WinningPoker", conflict).award_problem == "native_seat_net_mismatch"
    assert capture_native_summary("WinningPoker", source.replace("(PRR)", "(Tournament)")).status == "unsupported"
    assert capture_native_summary("WinningPoker", source.replace(". JP fee 0.24", "")).reason == "missing_summary"
    assert capture_native_summary("WinningPoker", source.replace("\n", "\r\n")) == capture_native_summary("WinningPoker", source)


def test_wpn_diagnostic_rejects_contradictory_outcome():
    source = SOURCE.read_text(encoding="utf-8")
    hand = parse(Winning, source)
    contradictory = source.replace("Wins: 118.50.", "Wins: 118.49.", 1)
    result = diagnose_financial_hand("WinningPoker", contradictory, hand)
    assert result.parsed.native.status == "conflicting"
    assert result.parsed.native.reason == "native_seat_net_mismatch"


def test_wpn_grouped_amounts_are_accepted_by_the_diagnostic_capture():
    source = SOURCE.read_text(encoding="utf-8")
    prefix, summary = source.split("------ Summary ------", 1)
    summary = re.sub(
        r"(Pot: |Rake |JP fee |Bets: |Collects: |Wins: |Loses: )(\d+(?:\.\d+)?)",
        lambda match: match[1] + f"{Decimal(match[2]) * 10:,.2f}", summary,
    )
    grouped = prefix.replace("Player0 (1017)", "Player0 (1,017)") + "------ Summary ------" + summary
    native = capture_native_summary("WinningPoker", grouped)
    assert native.status == "captured" and native.award_problem is None
    money = capture_wpn_money(grouped)
    assert money.status == "captured" and money.declared_awards == 477000
