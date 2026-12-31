"""The table and chord share the same contributing-hand selection."""

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows
from fpdb_3_legacy.GuiChipFlows import GuiChipFlows, _amount

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_stored_tournament_and_cash_amounts_use_hundredths():
    assert _amount(12345) == "123.45"
    assert _amount(5) == "0.05"


def test_flow_report_loads_and_selects_exact_hands(qtbot, monkeypatch):
    unit = FlowUnit("cash", "USD")
    hands = [
        HandLedger(i, unit, (SeatLedger(1, 1, 100, 0), SeatLedger(2, 2, 100, 195)), 200, 5)
        for i in (10, 11)
    ]
    report = aggregate_flows(hands)
    monkeypatch.setattr("fpdb_3_legacy.GuiChipFlows.load_flows", lambda _db, _filters: (report, {1: "A", 2: "B"}))
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.resize(900, 700)
    window.show()
    window.load()
    qtbot.waitUntil(lambda: window.report is not None, timeout=5000)
    qtbot.waitUntil(lambda: window.worker is None or window.worker.isFinished(), timeout=5000)
    assert window.table.rowCount() == 2
    window.mode.setCurrentIndex(window.mode.findData("net"))
    assert window.table.rowCount() == 1
    assert window.hands.count() == 2
    assert {window.hands.item(i).data(Qt.ItemDataRole.UserRole) for i in range(2)} == {10, 11}
    window.mode.setCurrentIndex(window.mode.findData("pot"))
    assert window.table.rowCount() == 3
    window.resize(640, 580)
    qtbot.waitUntil(lambda: window.tabs.count() == 2)
    window.tabs.setCurrentIndex(1)
    assert window.table.isVisible()
    window.resize(1000, 700)
    qtbot.waitUntil(lambda: window.tabs.count() == 0)
    window.chord.set_edges((), {})
    window.chord.repaint()
    assert not window.chord.paths
    window.start.setText("invalid")
    window.load()
    assert window.status.text() != "Loading flows…"


def test_tab_shutdown_joins_worker_and_disconnects_owned_database(qtbot):
    calls = []

    class Database:
        def disconnect(self):
            calls.append("disconnect")

    class Worker:
        def isRunning(self):
            return True

        def wait(self):
            calls.append("wait")

    window = GuiChipFlows(None, None, None, db=Database())
    qtbot.addWidget(window)
    window.owns_db = True
    window.worker = Worker()
    window.shutdown_workers()
    window.close_owned_database()
    window.close_owned_database()
    assert calls == ["wait", "disconnect"]
