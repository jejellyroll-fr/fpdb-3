"""A failed comparison leaves the first study available."""

from contextlib import nullcontext

import pytest

from fpdb_3_legacy.chip_flow_study import StudyCohort
from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows
from fpdb_3_legacy.GuiChipFlows import GuiChipFlows

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_second_period_failure_preserves_first_and_return(qtbot, monkeypatch):
    unit = FlowUnit("cash", "EUR")
    report = aggregate_flows([HandLedger(1, unit, (SeatLedger(1, 1, 100, 195), SeatLedger(2, 2, 100, 0)), 200, 5)])
    a = StudyCohort((1,), unit, 1, {}, 10)
    b = StudyCohort((2,), unit, 1, {}, 10)

    def load(_db, filters):
        if filters.hand_ids == (2,):
            raise RuntimeError("unavailable")
        return report, {1: "A", 2: "B"}

    monkeypatch.setattr("fpdb_3_legacy.GuiChipFlows.load_flows", load)
    monkeypatch.setattr("fpdb_3_legacy.GuiChipFlows.worker_database", lambda db: nullcontext(db))
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    calls = []
    window.load_study(a, b, return_to_study=lambda: calls.append("returned"))
    qtbot.waitUntil(lambda: window.report is not None, timeout=5000)
    assert window.report == report and window._comparison is False
    window.return_button.click()
    assert calls == ["returned"]
    window.shutdown_workers()
