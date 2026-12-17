"""Where a report's spare height goes, measured on the assembled screen (#1084).

Every report stacks the applied-filter bar above its results. A flow layout has
no height of its own, so the bar answers ``heightForWidth`` and the container
has to leave the rest to the results; when the bar is added without a stretch
factor it grows instead, and a band of blank space opens between the last chip
row and the table or the canvas. These tests measure widgets rather than compare
pixels, so they mean the same thing on every platform: the bar stays at its
content height, the results take the growth, and the gap between the two is the
layout's own spacing.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QWidget

from fpdb_3_legacy.filter_chips import Chip

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

SIZE = (1400, 900)
GROWN = (1400, 1120)

# One row at 1400 logical pixels, and enough chips to wrap at a narrow width.
CHIPS = (
    Chip("alice on PokerStars", "hero", removable=False),
    Chip("Games: Texas Holdem", "games"),
    Chip("Stakes: NL 0.05/0.10", "stakes"),
    Chip("Currency: USD", "currencies"),
)


def _application() -> None:
    """Create the QApplication when a test runs, not when the module is imported."""
    if QApplication.instance() is None:
        QApplication([])


def _sql():
    """The real query catalogue over SQLite: the reports build their own connection."""
    from fpdb_3_legacy import SQL

    return SQL.Sql(db_server="sqlite")


def _colors() -> dict[str, str]:
    return {
        "background": "#1e1e1e",
        "foreground": "#ffffff",
        "grid": "#444444",
        "line_down": "red",
        "line_up": "green",
        "line_showdown": "blue",
        "line_nonshowdown": "magenta",
        "line_ev": "orange",
        "line_hands": "green",
    }


def _loaded_filters(filters, *, sites=("PokerStars",), players=(("PokerStars", 8),)) -> None:
    """Stand in for a resolved population: the geometry does not depend on the rows."""
    filters.getSites = lambda: list(sites)
    filters.getHeroes = lambda: {site: "alice" for site in sites}
    filters.get_selected_players = lambda: list(players)
    filters.getSiteIds = lambda: {site: 2 for site in sites}
    filters.getLimits = lambda: ["All"]
    filters.getGames = lambda: []
    filters.getCurrencies = lambda: []
    filters.getGraphOps = lambda: ["$"]
    filters.getDates = lambda: ("1970-01-01 00:00:00", "2100-01-01 00:00:00")
    filters.mark_applied = lambda: None


def _graph_viewer(qtbot, legacy_config, _fresh_db):
    """Graph Viewer with one plotted series, so its canvas exists as on a populated DB."""
    from fpdb_3_legacy.GuiGraphViewer import GuiGraphViewer

    page = GuiGraphViewer(_sql(), legacy_config, None, colors=_colors())
    qtbot.addWidget(page)
    _loaded_filters(page.filters)
    with (
        patch("fpdb_3_legacy.GuiGraphViewer.gui_empty_state.show_no_data"),
        patch.object(
            GuiGraphViewer,
            "getRingProfitGraph",
            return_value=([0, 10, 25], [0, 8, 20], [0, 2, 5], [0, 9, 22], [0, 10, 25], ("USD",)),
        ),
    ):
        page.generateGraph(None)
    return page, page.plot_widget, page.graphBox, True


def _opponents_report(qtbot, legacy_config, _fresh_db):
    from fpdb_3_legacy.GuiOpponentsReport import GuiOpponentsReport

    page = GuiOpponentsReport(legacy_config, _sql(), None)
    qtbot.addWidget(page)
    _loaded_filters(page.filters)
    return page, page.view, page.stats_frame.layout(), True


def _tourney_player_stats(qtbot, legacy_config, fresh_db):
    from fpdb_3_legacy.GuiTourneyPlayerStats import GuiTourneyPlayerStats

    _forget_the_sidebar_layout(legacy_config)
    page = GuiTourneyPlayerStats(legacy_config, fresh_db, _sql(), None)
    qtbot.addWidget(page)
    _loaded_filters(page.filters)
    return page, page._pages, page.stats_frame.layout(), True


def _session_viewer(qtbot, legacy_config, _fresh_db):
    """Session Viewer with two plotted sessions, so its canvas exists."""
    from fpdb_3_legacy.GuiSessionViewer import GuiSessionViewer

    page = GuiSessionViewer(legacy_config, _sql(), None, None, colors=_colors())
    qtbot.addWidget(page)
    _loaded_filters(page.filters)
    page.generateGraph([(1, 0.0, 10.0, -2.0, 12.0), (2, 10.0, 25.0, 5.0, 30.0)])
    return page, page.plot_widget, page.graphBox.layout(), True


def _tourney_graph_viewer(qtbot, legacy_config, _fresh_db):
    """Tournament Graph Viewer, whose ICM checkbox sits between the bar and the canvas."""
    from fpdb_3_legacy.GuiTourneyGraphViewer import GuiTourneyGraphViewer

    page = GuiTourneyGraphViewer(_sql(), legacy_config, None, colors=_colors())
    qtbot.addWidget(page)
    _loaded_filters(page.filters)
    with (
        patch("fpdb_3_legacy.GuiTourneyGraphViewer.gui_empty_state.show_no_data"),
        patch.object(GuiTourneyGraphViewer, "getData", return_value=([0, 10, 25], ("USD",))),
    ):
        page.generateGraph(None)
    return page, page.plot_widget, page.graphBox, False


# report -> builder; the fourth element says whether the results follow the bar
# directly, or whether a control of the report stands between the two.
CASES = {
    "graph viewer": _graph_viewer,
    "opponents report": _opponents_report,
    "session viewer": _session_viewer,
    "tournament graph viewer": _tourney_graph_viewer,
    "tournament player stats": _tourney_player_stats,
}


def _show(qtbot, page: QWidget, size: tuple[int, int]) -> None:
    """Show the report at ``size`` and let every deferred layout pass settle."""
    _application()
    page.resize(*size)
    page.show()
    for _ in range(3):
        qtbot.wait(30)
        QApplication.processEvents()


def _top_left(widget: QWidget, window: QWidget) -> QPoint:
    return widget.mapTo(window, QPoint(0, 0))


# Reports whose results fill the right-hand side on their own. Session Viewer
# splits that side with its own table through a splitter, which shares the
# growth, so it is measured for its bar and its gap only.
WHOLE_COLUMN = ("graph viewer", "opponents report", "tournament player stats")


def _forget_the_sidebar_layout(config) -> None:
    """Keep a test's collapse state out of the configuration the repository ships."""
    config.get_table_layout = lambda _name: None
    config.set_table_layout = lambda _name, _value: None


def _build(name: str, qtbot, legacy_config, fresh_db):
    _forget_the_sidebar_layout(legacy_config)
    page, results, layout, follows = CASES[name](qtbot, legacy_config, fresh_db)
    _show(qtbot, page, SIZE)  # visible before the chips land, as a first load leaves it
    chips_bar = page.active_filters
    chips_bar.set_chips(CHIPS)
    _show(qtbot, page, SIZE)
    assert results is not None, "the report built no results widget, so there is nothing to measure"
    return page, chips_bar, results, layout, follows


@pytest.fixture(params=sorted(CASES), ids=sorted(CASES))
def report(request, qtbot, legacy_config, fresh_db):
    """One assembled report: the page, its bar, its first results widget and their layout."""
    return _build(request.param, qtbot, legacy_config, fresh_db)


@pytest.fixture(params=WHOLE_COLUMN, ids=WHOLE_COLUMN)
def whole_column_report(request, qtbot, legacy_config, fresh_db):
    """A report that owes all of its spare height to a single results widget."""
    return _build(request.param, qtbot, legacy_config, fresh_db)


def test_the_bar_keeps_its_content_height_when_the_window_grows(report, qtbot) -> None:
    """A taller window is not a taller bar: the bar never asks for the spare room."""
    page, chips_bar, _results, _layout, _follows = report
    before = chips_bar.height()
    _show(qtbot, page, GROWN)
    assert chips_bar.height() == before, "the applied-filter bar grew with the window instead of the results"
    assert before == chips_bar.heightForWidth(chips_bar.width()), "the bar does not even get the height its chips need"


def test_the_first_result_follows_the_last_chip_row_and_takes_the_growth(report, qtbot) -> None:
    """The results start one layout spacing below the bar and grow when the window does."""
    page, chips_bar, results, layout, follows = report
    if follows:
        bar_top = _top_left(chips_bar, page).y()
        result_top = _top_left(results, page).y()
        assert result_top == bar_top + chips_bar.height() + layout.spacing(), (
            f"the results start {result_top - (bar_top + chips_bar.height())}px below the bar, "
            f"not the {layout.spacing()}px the layout documents"
        )
    before = results.height()
    _show(qtbot, page, GROWN)
    assert results.height() > before, "the spare height did not reach the results"


def test_the_results_take_every_pixel_the_window_gains(whole_column_report, qtbot) -> None:
    """In a report whose results are the whole right-hand side, nothing else may absorb the growth."""
    page, _chips_bar, results, _layout, _follows = whole_column_report
    before = results.height()
    _show(qtbot, page, GROWN)
    assert results.height() - before == GROWN[1] - SIZE[1]


def test_the_tournament_placeholder_keeps_the_way_back_to_the_filters(qtbot, legacy_config, fresh_db) -> None:
    """The empty page is still a page of the report: hiding the sidebar must leave its rescue on screen."""
    from fpdb_3_legacy.GuiTourneyPlayerStats import GuiTourneyPlayerStats

    _forget_the_sidebar_layout(legacy_config)
    page = GuiTourneyPlayerStats(legacy_config, fresh_db, _sql(), None)
    qtbot.addWidget(page)
    _loaded_filters(page.filters)
    _show(qtbot, page, SIZE)
    assert page._pages.currentIndex() == 0, "this report did not start on its placeholder page"
    chips_bar = page.active_filters
    chips_bar.set_chips(CHIPS)
    chips_bar.set_sidebar_collapsed(True)
    _show(qtbot, page, SIZE)
    toggle = chips_bar.findChild(QWidget, "filterSidebarToggle")
    assert toggle is not None, "the bar offers no way back to the filters"
    assert toggle.text() == "Show filters" and toggle.isVisible(), "the way back is hidden on the empty report"
    assert chips_bar.isVisible()
    assert chips_bar.height() == chips_bar.heightForWidth(chips_bar.width()), "the empty report still gives the bar its spare height"
