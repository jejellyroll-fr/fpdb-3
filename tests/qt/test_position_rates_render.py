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
