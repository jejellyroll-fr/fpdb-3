"""Sorting and resizing keep the same flow evidence."""

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows
from fpdb_3_legacy.GuiChipFlows import GuiChipFlows

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_sorted_table_and_diagram_keep_selection(qtbot):
    unit = FlowUnit("cash", "EUR")
    hands = [HandLedger(i, unit, (SeatLedger(1, 1, n, 0), SeatLedger(2, 2, n, n * 2)), n * 2, 0)
             for i, n in ((10, 2), (30, 100))]
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.loaded(aggregate_flows(hands), {1: "Same", 2: "Same"})
    window.show()
    window._select_index(0)
    key = window.selection
    for width in (640, 799, 800, 1366, 2048):
        window.resize(width, 768)
        qtbot.wait(10)
        window.table.sortItems(2, Qt.SortOrder.DescendingOrder)
        window._select_key(key)
        assert window.selection == key
        assert window.table.item(window.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole) == key
        assert {window.hands.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(window.hands.count())} == {10, 30}


def test_zero_balance_chord_renders(qtbot):
    from fpdb_3_legacy.chip_flows import AggregateEdge, FlowEdge
    from fpdb_3_legacy.GuiChipFlows import FlowChord

    chord = FlowChord()
    qtbot.addWidget(chord)
    chord.set_edges((AggregateEdge(FlowEdge(1, None, 0, "balance_zero"), (1,)),), {1: "A"})
    chord.show()
    assert not chord.grab().isNull()
