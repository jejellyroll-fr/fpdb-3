"""Offline projection preview, including unpriced native amounts."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from fpdb_3_legacy.historical_fx import NativeAmount
from fpdb_3_legacy.historical_fx_dialog import HistoricalFxDialog

pytestmark = pytest.mark.qt


def test_preview_shows_coverage_and_missing_units(qtbot):
    stamp = datetime(2026, 1, 15, tzinfo=UTC)
    amounts = [
        NativeAmount(Decimal("2.50"), "EUR", stamp),
        NativeAmount(Decimal("7"), "mBTC", stamp, "SealsWithClubs"),
    ]
    dialog = HistoricalFxDialog(amounts)
    qtbot.addWidget(dialog)
    assert "2.50 EUR" in dialog.summary.text()
    assert "1/2" in dialog.summary.text()
    assert dialog.table.item(1, 3).text() == "unverified_unit"
    dialog.target.setCurrentText("USD")
    assert "0/2" in dialog.summary.text()
    assert amounts[0].amount == Decimal("2.50")


def test_loading_local_rates_updates_preview(qtbot, monkeypatch, tmp_path):
    path = tmp_path / "rates.csv"
    path.write_text("date,base,quote,rate,source\n2026-01-15,EUR,USD,1.25,synthetic\n", encoding="utf-8")
    monkeypatch.setattr(
        "fpdb_3_legacy.historical_fx_dialog.QFileDialog.getOpenFileName",
        lambda *_args: (str(path), ""),
    )
    dialog = HistoricalFxDialog([NativeAmount(Decimal(10), "EUR", datetime(2026, 1, 15, tzinfo=UTC))])
    qtbot.addWidget(dialog)
    dialog.load_rates()
    dialog.target.setCurrentText("USD")
    assert "12.50 USD" in dialog.summary.text()
    assert dialog.table.item(0, 3).text() == "synthetic"


def test_preview_discloses_unknown_and_undated(qtbot):
    dialog = HistoricalFxDialog([], excluded=3)
    qtbot.addWidget(dialog)
    assert "0/0" in dialog.summary.text()
    assert "3" in dialog.summary.text()


def test_all_rooms_projection_uses_dated_selection(qtbot, monkeypatch):
    from PySide6.QtWidgets import QDialog, QPushButton, QWidget

    from fpdb_3_legacy import native_room_totals_dialog as totals
    from fpdb_3_legacy.native_room_totals import NativeTotal, NativeUnit

    parent = QWidget()
    qtbot.addWidget(parent)
    reads = []
    parent.end_read_transaction = lambda: reads.append("closed")

    def selected(_filters, ledger=None):
        if ledger is not None:
            ledger.add(125, "USD", "2026-01-15 12:00:00", "PokerStars")
            ledger.undated = 1
        return {NativeUnit("cash", "USD"): NativeTotal(amount=125, count=3, unknown=1)}

    class Preview:
        def __init__(self, amounts, _parent, *, excluded):
            reads.append((tuple(amounts), excluded))

        def exec(self):
            return 0

    def open_projection(window):
        button = window.findChild(QPushButton)
        button.click()
        return 0

    monkeypatch.setattr(totals, "_selected_totals", selected)
    monkeypatch.setattr("fpdb_3_legacy.historical_fx_dialog.HistoricalFxDialog", Preview)
    monkeypatch.setattr(QDialog, "exec", open_projection)
    totals.show_native_totals(parent)
    assert reads[:2] == ["closed", "closed"]
    amounts, excluded = reads[2]
    assert len(amounts) == 1
    assert amounts[0].amount == Decimal("1.25")
    assert excluded == 2
