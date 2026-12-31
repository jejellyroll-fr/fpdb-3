"""Screen-sharing mode masks identifiers and blocks external navigation."""

import pytest

from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows
from fpdb_3_legacy.GuiChipFlows import GuiChipFlows

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_privacy_masks_visible_data_and_keeps_financial_selection(qtbot, monkeypatch):
    unit = FlowUnit("tournament", "chips", 987654)
    report = aggregate_flows([HandLedger(85126, unit, (SeatLedger(776655, 1, 100, 0),
                                                       SeatLedger(2, 2, 100, 195)), 200, 5)])
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.loaded(report, {776655: "SENTINEL_NAME", 2: "SENTINEL_NAME"},
                  ({85126: "2026-12-31 13:15:00"}, {85126: "Ah Kh"}))
    key = window.selection
    window.privacy.setChecked(True)
    assert window.selection == key
    text = " ".join([window.unit.currentText(), window.group_status.text(), window.inspector_status.text(),
                     window.hands.item(0).text(), window.sankey.accessibleDescription()] +
                    [window.table.item(r, c).text() for r in range(window.table.rowCount())
                     for c in range(window.table.columnCount())])
    for secret in ("SENTINEL_NAME", "987654", "85126", "776655", "2026-12-31", "Ah Kh"):
        assert secret not in text
    assert not window.replay_button.isEnabled() and not window.viewer_button.isEnabled()
    monkeypatch.setattr(window, "open_hand", lambda _hand: pytest.fail("unmasked replay"))
    window._replay_selected()
    window.failed("/private/SENTINEL_NAME")
    assert "SENTINEL_NAME" not in window.status.text()
    window.privacy.setChecked(False)
    assert window.selection == key


def test_diagram_and_table_visible_after_compact_resize(qtbot):
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.resize(640, 580)
    window.show()
    qtbot.wait(20)
    window.resize(1366, 768)
    qtbot.wait(20)
    assert window.views.isVisible()
    assert window.table.isVisible()
