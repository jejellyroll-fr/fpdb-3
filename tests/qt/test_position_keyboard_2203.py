"""Keyboard selection stays linked across the position table and chart."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.ring_stats.views.positional_view import PositionalTab

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_seat_arrows_update_selection_and_handoff(qtbot):
    tab = PositionalTab()
    qtbot.addWidget(tab)
    tab.resize(1100, 650)
    roles = ("SB", "BB", "UTG", "MP", "CO", "Btn")
    rows = {
        role: {
            "role": role, "position_seats": 6, "position_base": "hold", "position_capacity": 6,
            "n": 4, "vpip": 50, "pfr": 25, "vpip_hits": 2, "vpip_chances": 4, "vpip_covered": 4,
            "pfr_hits": 1, "pfr_chances": 4, "pfr_covered": 4, "net_by_currency": {},
            "dashboard_bb_sum": 0, "dashboard_bb_hands": 0,
        }
        for role in roles
    }
    tab.update_position_data(rows)
    with qtbot.waitActive(tab, timeout=5000):
        tab.show()
        tab.activateWindow()
    tab.metric_combo.setFocus()
    for _ in range(80):
        if QApplication.focusWidget() is tab._buttons["SB"]:
            break
        qtbot.keyClick(QApplication.focusWidget() or tab, Qt.Key.Key_Tab)
    assert tab._buttons["SB"].hasFocus()
    requested = []
    tab.hands_requested.connect(lambda *args: requested.append(args))
    qtbot.keyClick(tab._buttons["SB"], Qt.Key.Key_Right)
    assert tab.selected_role == "BB"
    assert tab._buttons["BB"].hasFocus()
    assert tab.comparison.item(tab.comparison.currentRow(), 0).data(Qt.ItemDataRole.UserRole) == "BB"
    qtbot.keyClick(tab._buttons["BB"], Qt.Key.Key_Left)
    assert tab.selected_role == "SB"
    qtbot.keyClick(tab._buttons["SB"], Qt.Key.Key_Left)
    assert tab.selected_role == "Btn"
    qtbot.keyClick(tab.view_hands, Qt.Key.Key_Space)
    assert requested and requested[-1][0] == "Btn"
