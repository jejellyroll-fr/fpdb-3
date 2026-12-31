"""Unavailable and contextual position rates remain visible in the report."""

from fpdb_3_legacy.ring_stats.views.positional_view import PositionalTab, position_total


def _row(role, size, vpip, pfr):
    return {"role": role, "position_seats": size, "n": 2, "vpip": vpip, "pfr": pfr,
            "vpip_hits": 0, "vpip_chances": 0, "vpip_covered": 0,
            "pfr_hits": 0, "pfr_chances": 0, "pfr_covered": 0,
            "net_by_currency": {}, "dashboard_bb_sum": 0, "dashboard_bb_hands": 0}


def test_missing_position_rates_render_without_errors(qtbot):
    tab = PositionalTab()
    qtbot.addWidget(tab)
    tab.show()
    rows = {"Btn/SB": _row("Btn/SB", 2, None, 0), "BB": _row("BB", 2, 0, None)}
    tab.update_position_data(rows)
    assert tab.comparison.item(0, 3).text() == "—"
    assert tab.comparison.item(0, 4).text() == "0.0%"
    assert tab.comparison.item(1, 3).text() == "0.0%"
    assert position_total(list(rows.values()))["vpip"] is None
    tab.update_position_data({"6-max · SB": _row("SB", 6, 1, 0),
                              "9-max · SB": _row("SB", 9, 2, None)})
    assert [tab.comparison.item(i, 0).text() for i in range(2)] == ["6-max · SB", "9-max · SB"]


def test_net_keeps_cents_in_comparison(qtbot):
    tab = PositionalTab()
    qtbot.addWidget(tab)
    row = _row("CO", 6, 0, 0)
    row["net_by_currency"] = {"EUR": 1.23}
    tab.update_position_data({"CO": row})
    tab.metric_combo.setCurrentIndex(tab.metric_combo.count() - 1)
    assert tab.comparison.item(0, 1).text() == "1.23 EUR"
