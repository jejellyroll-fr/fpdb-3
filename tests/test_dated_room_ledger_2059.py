"""Dated report values retain their units and UTC dates."""

from datetime import UTC, datetime
from decimal import Decimal

from fpdb_3_legacy.historical_fx import RateBook, project_totals
from fpdb_3_legacy.native_room_totals import DatedNativeLedger, _cash_totals


def test_dated_ledger_keeps_utc_rollover_and_unverified_units():
    ledger = DatedNativeLedger()
    ledger.add(125, "USD", "2026-01-16T00:30:00+02:00", "PokerStars")
    ledger.add(700, "mBTC", datetime(2026, 1, 16, tzinfo=UTC), "SealsWithClubs")
    ledger.add(100, "USD", None, "PokerStars")
    ledger.add(100, "USD", "invalid", "PokerStars")
    assert ledger.undated == 2
    assert ledger.amounts[0].day.isoformat() == "2026-01-15"
    result = project_totals(RateBook(), ledger.amounts, "USD")
    assert (result.rounded(), result.covered, result.count) == (Decimal("1.25"), 1, 2)
    assert list(result.unconverted.values()) == [Decimal(7)]


def test_cash_ledger_obeys_same_filters_and_keeps_bb_native():
    rows = [
        ("A", "USD", "holdem", "nl", 100, 6, 1, 1, 250, "2026-01-15 12:00:00"),
        ("B", "EUR", "holdem", "nl", 100, 6, 1, 1, 400, "2026-01-15 13:00:00"),
        ("A", "USD", "holdem", "nl", 100, 6, 1, 0, None, "2026-01-15 14:00:00"),
    ]
    ledger = DatedNativeLedger()
    totals = _cash_totals(rows, {("nl", 100)}, {"holdem"}, {"USD"}, {}, ledger)
    total = next(iter(totals.values()))
    assert (total.amount, total.unknown, total.bb_per_100) == (250, 1, Decimal(250))
    assert [a.amount for a in ledger.amounts] == [Decimal("2.50")]
    assert project_totals(RateBook(), ledger.amounts, "USD").rounded() == Decimal("2.50")
