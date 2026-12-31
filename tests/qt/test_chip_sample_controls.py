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
    qtbot.waitUntil(lambda: not window.worker.isRunning(), timeout=5000)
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
