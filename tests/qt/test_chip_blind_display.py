"""Switching units preserves the selected player and exact hands."""

import pytest

from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows
from fpdb_3_legacy.GuiChipFlows import GuiChipFlows

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_bb_switch_preserves_selection_and_native_values(qtbot):
    unit = FlowUnit("cash", "EUR")
    hands = [
        HandLedger(1, unit, (SeatLedger(1, 1, 100, 200), SeatLedger(2, 2, 100, 0)), 200, 0),
        HandLedger(2, unit, (SeatLedger(1, 1, 100, 0), SeatLedger(2, 2, 100, 200)), 200, 0),
    ]
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.loaded(aggregate_flows(hands), {1: "A", 2: "B"}, ({}, {}, {1: 50, 2: 100}))
    key = window.selection
    window.bb.setChecked(True)
    assert window.selection == key
    assert "BB" in window.table.item(0, 2).text()
    window.bb.setChecked(False)
    assert window.selection == key
    assert "BB" not in window.table.item(0, 2).text()
