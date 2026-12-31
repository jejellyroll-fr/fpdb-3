"""Unavailable position rates remain distinct from zero in both renderers."""

from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.ring_stats.views.positional_view import PositionalTab


def test_missing_position_rates_render_without_errors(qtbot):
    tab = PositionalTab()
    qtbot.addWidget(tab)
    tab.show()
    tab.update_position_data({"SB": {"n": 2, "vpip": None, "pfr": 0.0},
                              "BB": {"n": 1, "vpip": 0.0, "pfr": None}})
    QApplication.processEvents()
    assert not tab.poker_table.grab().isNull()
    bars = [item for item in tab.canvas.items() if hasattr(item, "opts") and "height" in item.opts]
    assert len(bars) == 2
    assert all(list(item.opts["height"]) == [0.0] for item in bars)


def test_position_contexts_and_heads_up_remain_visible(qtbot):
    tab = PositionalTab()
    qtbot.addWidget(tab)
    tab.show()
    tab.update_position_data({"Btn/SB": {"role": "Btn/SB", "position_seats": 2, "vpip": 0, "pfr": None},
                              "BB": {"role": "BB", "position_seats": 2, "vpip": 25, "pfr": 10}})
    assert tab.poker_table.isVisible()
    assert "Btn/SB" in tab.poker_table.position_data
    tab.update_position_data({"6-max · SB": {"role": "SB", "position_seats": 6, "vpip": 1},
                              "9-max · SB": {"role": "SB", "position_seats": 9, "vpip": 2}})
    assert not tab.poker_table.isVisible()
    assert [tick[1] for tick in tab.canvas.getAxis("bottom")._tickLevels[0]] == ["6-max · SB", "9-max · SB"]


def test_position_views_keep_source_identity_on_refresh(qtbot):
    from fpdb_3_legacy.ring_stats.controller import RingStatsController

    tab = PositionalTab()
    qtbot.addWidget(tab)
    tab.show()
    columns = ["plposition", "n", "position_seats", "position_base", "currency", "net"]
    rows = [(code, 1, 9, "hold", "EUR", i + 1)
            for i, code in enumerate(["S", "B", "0", "1", "2", "3", "4", "5", "6"])]
    aggregate = RingStatsController._aggregate_positions
    tab.update_position_data(aggregate(rows, columns))
    co = tab.poker_table.position_data["CO"]
    assert co["source_positions"] == ["1"] and co["net"] == 4
    ticks = dict(tab.canvas.getAxis("bottom")._tickLevels[0])
    assert ticks[list(tab.poker_table.position_data).index("CO")] == "CO"
    tab.update_position_data(aggregate([("1", 1, 6, "hold", "EUR", 15),
                                        ("?", 1, 6, "hold", "EUR", 2)], columns))
    assert tab.poker_table.position_data == {}
    assert [label for _, label in tab.canvas.getAxis("bottom")._tickLevels[0]] == ["CO", "Unclassified (?)"]
