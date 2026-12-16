"""Apply and Reset stay in view under the scrolling filters; density re-spaces them (#951)."""

# pylint: disable=cyclic-import  # Filters and ThemeManager import each other in the application itself

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QCheckBox, QPushButton, QScrollArea, QVBoxLayout, QWidget

from fpdb_3_legacy.Filters import Filters
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows, pytest.mark.usefixtures("collected_widgets")]


@pytest.fixture
def filters(fresh_db) -> Filters:
    # Not registered with qtbot: the tests that build a sidebar hand it to the scroll area,
    # and the sidebar is what gets closed. The others register the panel themselves.
    return Filters(fresh_db, {"Heroes": True, "Sites": True, "Dates": True, "Button2": True})


def test_buttons_live_in_a_footer_outside_the_scroll_area(qtbot, filters) -> None:
    sidebar = filters.build_sidebar()
    qtbot.addWidget(sidebar)
    scroll = sidebar.findChild(QScrollArea)
    assert scroll is not None and scroll.widget() is filters
    assert filters.Button2.parentWidget() is not None
    assert not filters.isAncestorOf(filters.Button2)
    assert filters._footer is not None and filters._footer.isAncestorOf(filters.Button2)
    assert filters._footer.isAncestorOf(filters.reset_button)


def test_apply_still_runs_its_callback_from_the_footer(qtbot, filters) -> None:
    sidebar = filters.build_sidebar()
    qtbot.addWidget(sidebar)
    calls: list[int] = []
    filters.registerButton2Callback(lambda: calls.append(1))
    filters.Button2.click()
    assert calls == [1]


def test_rebuild_keeps_the_footer_buttons_and_their_wiring(qtbot, filters) -> None:
    sidebar = filters.build_sidebar()
    qtbot.addWidget(sidebar)
    calls: list[int] = []
    filters.registerButton2Name("Refresh")
    filters.registerButton2Callback(lambda: calls.append(1))
    filters.rebuild()
    assert filters.Button2.text() == "Refresh"
    assert filters._footer is not None and filters._footer.isAncestorOf(filters.Button2)
    assert len(filters._footer.findChildren(QPushButton)) == 2  # Apply + Reset, no leftover pair
    filters.Button2.click()
    assert calls == [1]


def test_without_a_sidebar_the_buttons_stay_in_the_panel(qtbot, filters) -> None:
    qtbot.addWidget(filters)
    assert filters.isAncestorOf(filters.Button2)


def test_reset_restores_defaults_without_applying(qtbot, filters) -> None:
    qtbot.addWidget(filters)
    filters.cbGames = {k: QCheckBox(k, filters) for k in ("holdem", "omahahi")}
    calls: list[int] = []
    filters.registerButton2Callback(lambda: calls.append(1))
    filters.cbGames["holdem"].setChecked(False)
    filters.reset_button.click()
    assert all(box.isChecked() for box in filters.cbGames.values())
    assert not calls


def test_changing_density_restyles_open_sidebars(qtbot, filters) -> None:
    qtbot.addWidget(filters)
    manager = ThemeManager()
    original = manager.get_filter_density()
    try:
        assert manager.set_filter_density("comfortable", save=False)
        assert filters.layout().spacing() == 10
        assert "padding: 6px 10px" in filters.styleSheet()
        # The spacing is the gap between two rows of the sidebar, which the density keeps
        # inside 6..8px at the compact and standard densities (#1088).
        assert manager.set_filter_density("compact", save=False)
        assert filters.layout().spacing() == 6
        assert not manager.set_filter_density("roomy", save=False)
    finally:
        manager.set_filter_density(original, save=False)


def test_reset_also_clears_all_players_and_its_minimum_hands(qtbot, fresh_db) -> None:
    """ "All players" makes the queries ignore the hero: a reset that kept it would still load everyone."""
    panel = Filters(fresh_db, {"Heroes": True, "Sites": True, "GroupsAll": True, "Button2": True})
    qtbot.addWidget(panel)
    panel.cbGroups["allplayers"].setChecked(True)
    panel.phands.setValue(50)
    panel.reset_button.click()
    assert not panel.cbGroups["allplayers"].isChecked()
    assert panel.phands.value() == panel.phands.minimum()


def test_a_theme_change_restyles_the_detached_footer(qtbot, filters) -> None:
    """The footer is a sibling of the panel, so the panel's own refresh does not reach it.

    The polish writes the application's stylesheet, and a stylesheet outlives the test
    that installed it: left in place, its padding grew every later window's minimum
    size and ``test_responsive_layout.py`` no longer fitted a 1024x640 laptop (#1086).
    """
    sidebar = filters.build_sidebar()
    qtbot.addWidget(sidebar)
    assert filters._footer is not None
    with application_state():
        filters._footer.setStyleSheet("/* stale */")
        ThemeManager().apply_legacy_polish()
        assert filters._footer.styleSheet() != "/* stale */"
        assert filters._footer.styleSheet() == filters.styleSheet()


def test_a_report_can_wrap_the_filters_in_its_own_panel(qtbot, filters) -> None:
    panel = QWidget()
    layout = QVBoxLayout(panel)
    layout.addWidget(filters)
    sidebar = filters.build_sidebar(panel)
    qtbot.addWidget(sidebar)
    scroll = sidebar.findChild(QScrollArea)
    assert scroll is not None and scroll.widget() is panel
    assert filters._footer is not None and filters._footer.isAncestorOf(filters.Button2)


def test_the_sidebar_collapse_uses_one_layout_for_every_report(qtbot, filters) -> None:
    saved: dict = {}
    filters.conf.get_table_layout = saved.get
    filters.conf.set_table_layout = saved.__setitem__
    sidebar = filters.build_sidebar()
    qtbot.addWidget(sidebar)
    filters.sidebar_collapse.set_collapsed(True)
    assert saved == {"filter_sidebar": {"width": 280, "collapsed": True}}
    toggle_bar = filters.create_active_bar(apply_button=1)
    assert toggle_bar.findChild(QWidget, "filterSidebarToggle") is not None
