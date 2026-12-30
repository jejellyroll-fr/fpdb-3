"""Offline projection preview, including unpriced native amounts."""

from datetime import UTC, datetime
from decimal import Decimal

from fpdb_3_legacy.historical_fx import NativeAmount
from fpdb_3_legacy.historical_fx_dialog import HistoricalFxDialog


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
