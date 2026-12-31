"""Replay and sorting operate on distinct hand IDs."""

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows
from fpdb_3_legacy.GuiChipFlows import GuiChipFlows

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_replay_and_viewer_use_exact_ids(qtbot, monkeypatch):
    unit = FlowUnit("cash", "EUR")
    seats = (SeatLedger(1, 1, 100, 0), SeatLedger(2, 2, 100, 195))
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.loaded(aggregate_flows([HandLedger(i, unit, seats, 200, 5) for i in (11, 42)]), {1: "A", 2: "B"},
                  ({11: "2025-01-01", 42: "2026-01-01"}, {}))
    calls = []
    monkeypatch.setattr(window, "open_hand", calls.append)
    monkeypatch.setattr("fpdb_3_legacy.GuiChipFlows.open_exact_viewer", lambda owner, ids: calls.append(ids) or True)
    window.hand_order.setCurrentIndex(1)
    assert window.hands.item(0).data(Qt.ItemDataRole.UserRole) == 42
    assert window.hands.currentItem().data(Qt.ItemDataRole.UserRole) == 11
    window.hands.setCurrentRow(0)
    window.replay_button.click()
    window.hands.itemDoubleClicked.emit(window.hands.item(0))
    window.viewer_button.click()
    assert calls == [42, 42, [42, 11]]
    window.start.setText("2026-01-01")
    assert not window.replay_button.isEnabled() and not window.viewer_button.isEnabled()
