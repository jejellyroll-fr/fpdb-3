"""test_ring_stats_views.py

Unit tests verifying pyqtgraph views instantiation and plot updates.
"""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.qt


def get_qapp():
    return QApplication.instance() or QApplication([])


def test_dashboard_tab_pyqtgraph_plot(qtbot):
    get_qapp()
    from fpdb_3_legacy.ring_stats.views.dashboard_view import DashboardTab

    tab = DashboardTab()
    qtbot.addWidget(tab)

    summary_stats = {
        "hands": 1500,
        "net": 250.50,
        "currency": "EUR",
        "vpip": 24.5,
        "pfr": 19.2,
        "pf3": 8.1,
        "aggfac": 2.75,
    }
    profits = (
        np.array([10.0, 25.0, 50.0, 100.0]),
        np.array([5.0, 15.0, 30.0, 60.0]),
        np.array([5.0, 10.0, 20.0, 40.0]),
        np.array([12.0, 28.0, 55.0, 105.0]),
        np.array([10.0, 24.0, 47.0, 90.0]),
    )

    tab.update_data(summary_stats, profits)
    from fpdb_3_legacy.localized_formats import format_number
    assert tab.card_hands.value_label.text() == format_number(1500, 0)


def test_positional_tab_pyqtgraph_plot(qtbot):
    get_qapp()
    from fpdb_3_legacy.ring_stats.views.positional_view import PositionalTab

    tab = PositionalTab()
    qtbot.addWidget(tab)

    position_stats = {
        "SB": {"vpip": 35.0, "pfr": 25.0, "net": -50.0, "currency": "EUR"},
        "BB": {"vpip": 40.0, "pfr": 15.0, "net": -120.0, "currency": "EUR"},
        "Btn": {"vpip": 28.0, "pfr": 22.0, "net": 340.0, "currency": "EUR"},
        "CO": {"vpip": 24.0, "pfr": 19.0, "net": 180.0, "currency": "EUR"},
    }

    tab.update_position_data(position_stats)
    assert tab.poker_table.table_size == 6


def test_starting_hands_tab_pyqtgraph_plot(qtbot):
    get_qapp()
    from fpdb_3_legacy.ring_stats.views.starting_hands_view import StartingHandsTab

    tab = StartingHandsTab()
    qtbot.addWidget(tab)

    omaha_stats = [
        {"hand": "AAKKds", "n": 10},
        {"hand": "QJT9ss", "n": 25},
        {"hand": "8765r", "n": 15},
    ]

    tab.update_omaha_data(omaha_stats, "omaha4")
    assert tab.active_mode == "omaha"


def test_dashboard_shows_each_currency_instead_of_their_sum(qtbot):
    """-51.20 USD and +1.98 EUR used to read "-€49.22": a sum in no currency, labelled EUR."""
    get_qapp()
    from fpdb_3_legacy.localized_formats import format_currency
    from fpdb_3_legacy.ring_stats.views.dashboard_view import DashboardTab

    tab = DashboardTab()
    qtbot.addWidget(tab)
    summary_stats = {
        "hands": 6,
        "net": None,
        "currency": "",
        "net_by_currency": {"USD": -51.2, "EUR": 1.98},
        "vpip": 83.3,
        "pfr": 66.7,
        "pf3": 0.0,
        "aggfac": 0.33,
    }

    tab.update_data(summary_stats, ([0.0, -51.2],))

    text = tab.card_net.value_label.text()
    assert text == f"{format_currency(-51.2, 'USD')} · {format_currency(1.98, 'EUR', show_plus=True)}"
    assert tab.card_net.value_label.objectName() == "kpiValue"  # neither all won nor all lost
    assert tab.card_net.toolTip()


def test_a_seat_played_in_two_currencies_is_wide_enough_for_both(qtbot):
    get_qapp()
    from PySide6.QtGui import QFont, QFontMetrics

    from fpdb_3_legacy.ring_stats.money import format_by_currency
    from fpdb_3_legacy.ring_stats.views.positional_view import PositionalTab

    tab = PositionalTab()
    qtbot.addWidget(tab)
    totals = {"USD": -1234.56, "EUR": 789.01}
    tab.update_position_data(
        {"Btn": {"vpip": 30.0, "pfr": 20.0, "net": None, "currency": "", "net_by_currency": totals}},
    )
    tab.resize(900, 600)
    tab.show()
    qtbot.waitExposed(tab)

    # Painting must not fail on a position with no single total.
    assert not tab.poker_table.grab().isNull()
    font = QFont()
    font.setPointSize(7)
    font.setBold(True)
    assert QFontMetrics(font).horizontalAdvance(format_by_currency(totals)) > 75


def test_a_starting_hand_tooltip_lists_each_currency(qtbot):
    get_qapp()
    from fpdb_3_legacy.localized_formats import format_currency
    from fpdb_3_legacy.ring_stats.views.starting_hands_view import StartingHandsTab

    tab = StartingHandsTab()
    qtbot.addWidget(tab)
    tab.update_holdem_data(
        {"AKs": {"n": 2.0, "net": None, "vpip": 100.0, "net_by_currency": {"USD": -97.0, "EUR": 12.0}}},
    )

    tooltip = tab.holdem_cells["AKs"].toolTip()
    assert format_currency(-97.0, "USD") in tooltip
    assert format_currency(12.0, "EUR", show_plus=True) in tooltip
