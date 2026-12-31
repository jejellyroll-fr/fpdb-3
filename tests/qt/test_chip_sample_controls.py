"""Sample state and coverage remain scoped while queries change."""

import threading

import pytest
from PySide6.QtCore import QDate

from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows
from fpdb_3_legacy.GuiChipFlows import GuiChipFlows

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def sample_report():
    seats = (SeatLedger(1, 1, 100, 0), SeatLedger(2, 2, 100, 195))
    return aggregate_flows([
        HandLedger(1, FlowUnit("cash", "EUR"), seats, 200, 5),
        HandLedger(2, FlowUnit("cash", "USD"), seats, 200, 5),
        HandLedger(3, FlowUnit("cash", "USD"), seats, 200, 4),
    ])


def test_coverage_separates_global_and_group(qtbot):
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.loaded(sample_report(), {1: "A", 2: "B"})
    assert "3" in window.status.text() and "2" in window.status.text()
    assert "1" in window.group_status.text()
    assert "0.05" in window.group_status.text()
    window.unit.setCurrentIndex(1)
    assert "1" in window.group_status.text()


def test_edit_invalidates_inflight_and_ignores_late_result(qtbot, monkeypatch):
    gate = threading.Event()
    def delayed(_db, _filters):
        gate.wait(5)
        return sample_report(), {1: "A", 2: "B"}
    monkeypatch.setattr("fpdb_3_legacy.GuiChipFlows.load_flows", delayed)
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.load()
    window.start.setText("2026-01-01")
    assert window.report is None
    gate.set()
    qtbot.waitUntil(lambda: not window._workers, timeout=5000)
    qtbot.wait(50)
    assert window.report is None
    assert window.hands.count() == 0
    assert window.run_button.isEnabled()
    window.shutdown_workers()


def test_presets_use_local_calendar_and_keep_unbounded(qtbot):
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    today = QDate.currentDate()
    window.apply_period("week")
    assert window.start.text() == today.addDays(-6).toString("yyyy-MM-dd")
    assert window.end.text() == today.toString("yyyy-MM-dd")
    window.apply_period("all")
    assert not window.start.text() and not window.end.text()

def test_manual_dates_reset_preset_and_can_reapply(qtbot):
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.period.setCurrentIndex(window.period.findData("today"))
    today = window.start.text()
    window.start.setText("2026-01-01")
    assert window.period.currentData() == "custom"
    window.period.setCurrentIndex(window.period.findData("today"))
    assert window.start.text() == today


def test_only_latest_query_waits_for_active_worker(qtbot, monkeypatch):
    gate = threading.Event()
    calls = []

    def delayed(_db, filters):
        calls.append(filters.date_from)
        if len(calls) == 1:
            gate.wait(5)
        return sample_report(), {1: "A", 2: "B"}

    monkeypatch.setattr("fpdb_3_legacy.GuiChipFlows.load_flows", delayed)
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.load()
    qtbot.waitUntil(lambda: len(calls) == 1)
    for day in ("2026-01-01", "2026-01-02"):
        window.start.setText(day)
        window.load()
    assert len(window._workers) == 1
    assert calls == [""]
    gate.set()
    qtbot.waitUntil(lambda: window.report is not None, timeout=5000)
    qtbot.waitUntil(lambda: not window._workers, timeout=5000)
    assert calls == ["", "2026-01-02"]
    assert window.worker is None
    window.shutdown_workers()


def test_excluded_sample_keeps_global_totals(qtbot):
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    report = aggregate_flows([HandLedger(1, FlowUnit("cash", "USD"), (), None, None)])
    window.loaded(report, {})
    assert "1" in window.status.text() and "0" in window.status.text()
    assert report.exclusions[0][0] in window.status.text()
