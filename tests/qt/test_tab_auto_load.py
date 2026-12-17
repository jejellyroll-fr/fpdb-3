"""Graph, session and tournament-stats tabs load when shown, not on Refresh (#943)."""

# pylint: disable=protected-access,redefined-outer-name,unused-argument  # stubbed queries; pytest fixtures

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QWidget

from fpdb_3_legacy import gui_empty_state, tab_auto_load
from fpdb_3_legacy.GuiGraphViewer import GuiGraphViewer
from fpdb_3_legacy.GuiSessionViewer import GuiSessionViewer
from fpdb_3_legacy.GuiTourneyGraphViewer import GuiTourneyGraphViewer
from fpdb_3_legacy.GuiTourneyPlayerStats import GuiTourneyPlayerStats
from fpdb_3_legacy.tab_auto_load import TabAutoLoad

pytestmark = pytest.mark.qt

COLORS = {
    "background": "#000000",
    "foreground": "#ffffff",
    "grid": "#444444",
    "line_down": "red",
    "line_up": "green",
    "line_showdown": "blue",
    "line_ev": "orange",
    "line_hands": "green",
}


def _settle(qtbot) -> None:
    """Let the deferred load run: it waits for the next turn of the event loop."""
    qtbot.wait(20)


@pytest.fixture
def page(qtbot):
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.show()
    return widget


def test_the_first_show_loads_once_and_switching_back_does_not_reload(qtbot, page) -> None:
    calls: list[int] = []
    loader = TabAutoLoad(page, lambda: calls.append(1), "test")

    assert loader.refresh_if_stale() is True
    assert loader.refresh_if_stale() is False  # already scheduled: one load
    _settle(qtbot)
    assert calls == [1]

    assert loader.refresh_if_stale() is False  # shown again, data current
    _settle(qtbot)
    assert calls == [1]


def test_an_import_makes_the_next_show_load_again(qtbot, page) -> None:
    calls: list[int] = []
    loader = TabAutoLoad(page, lambda: calls.append(1), "test")
    loader.refresh_if_stale()
    _settle(qtbot)

    loader.mark_stale()
    loader.refresh_if_stale()
    _settle(qtbot)

    assert calls == [1, 1]


def test_a_tab_switched_away_before_its_load_stays_stale(qtbot, page) -> None:
    calls: list[int] = []
    loader = TabAutoLoad(page, lambda: calls.append(1), "test")

    loader.refresh_if_stale()
    page.hide()
    _settle(qtbot)
    assert not calls
    assert loader.stale

    page.show()
    loader.refresh_if_stale()
    _settle(qtbot)
    assert calls == [1]


def test_a_failed_load_is_retried_on_the_next_show(qtbot, page) -> None:
    attempts: list[int] = []

    def load() -> None:
        attempts.append(1)
        if len(attempts) == 1:
            msg = "database went away"
            raise RuntimeError(msg)

    loader = TabAutoLoad(page, load, "test")
    loader.refresh_if_stale()
    _settle(qtbot)
    assert loader.stale

    loader.refresh_if_stale()
    _settle(qtbot)
    assert len(attempts) == 2
    assert not loader.stale


def test_the_load_is_interactive_work_and_ends_its_read_transaction(qtbot, page, monkeypatch) -> None:
    names: list[str] = []

    @contextlib.contextmanager
    def recording(name: str) -> Iterator[None]:
        names.append(name)
        yield

    monkeypatch.setattr(tab_auto_load, "interactive_work", recording)
    page.filters = MagicMock()  # type: ignore[attr-defined]
    seen_automatic: list[bool] = []
    loader = TabAutoLoad(page, lambda: seen_automatic.append(gui_empty_state.is_automatic_load(page)), "ring-graph")

    loader.refresh_if_stale()
    _settle(qtbot)

    assert names == ["tab-auto-load:ring-graph"]
    assert seen_automatic == [True]
    assert not gui_empty_state.is_automatic_load(page)
    page.filters.end_read_transaction.assert_called_once_with()  # type: ignore[attr-defined]


@patch("PySide6.QtWidgets.QMessageBox.exec")
def test_an_automatic_load_finding_nothing_raises_no_popup(mock_exec, page) -> None:
    with gui_empty_state.automatic_load(page):
        gui_empty_state.show_no_data(page, gui_empty_state.NoDataReason.NO_HERO)
    mock_exec.assert_not_called()

    gui_empty_state.show_no_data(page, gui_empty_state.NoDataReason.NO_HERO)  # Refresh pressed
    mock_exec.assert_called_once()


# --------------------------------------------------------------------------- #
# The four tabs                                                                #
# --------------------------------------------------------------------------- #
@pytest.fixture
def db():
    mock_db = MagicMock()
    mock_db.backend = 4
    mock_db.get_player_site_id.return_value = 2
    mock_db.get_player_name_by_id.return_value = "alice"
    with patch("fpdb_3_legacy.Database.Database", return_value=mock_db):
        yield mock_db


@pytest.fixture
def conf():
    mock_conf = MagicMock()
    mock_conf.get_import_parameters.return_value = {}
    mock_conf.get_default_paths.return_value = {}
    mock_conf.get_gui_tourney_stat_params.return_value = []
    return mock_conf


@pytest.fixture
def sql():
    mock_sql = MagicMock()
    mock_sql.query = {"sessionStats": "SELECT 1"}
    return mock_sql


def _filters(*, hero: bool) -> MagicMock:
    filters = MagicMock()
    filters.getSites.return_value = ["PokerStars"] if hero else []
    filters.get_selected_players.return_value = [("PokerStars", 8)] if hero else []
    filters.getSiteIds.return_value = {"PokerStars": 2}
    filters.getHeroes.return_value = {"PokerStars": "alice"} if hero else {}
    filters.getLimits.return_value = ["All"]
    filters.getGames.return_value = ["holdem"]
    filters.getCurrencies.return_value = ["USD"]
    filters.getGraphOps.return_value = ["$"]
    filters.getSeats.return_value = None
    filters.getDates.return_value = ("2026-01-01 00:00:00", "2026-12-31 23:59:59")
    return filters


def _shown(qtbot, viewer):
    qtbot.addWidget(viewer)
    viewer.show()
    viewer.refresh_if_stale()  # what the main window does when the tab becomes current
    _settle(qtbot)
    return viewer


@patch("PySide6.QtWidgets.QMessageBox.exec")
def test_the_ring_graph_loads_on_first_open(mock_exec, qtbot, db, conf, sql, monkeypatch) -> None:
    viewer = GuiGraphViewer(sql, conf, None, COLORS)
    viewer.filters = _filters(hero=True)
    query = MagicMock(return_value=(None, None, None, None, None, ()))
    monkeypatch.setattr(viewer, "getRingProfitGraph", query)

    _shown(qtbot, viewer)

    query.assert_called_once()
    mock_exec.assert_not_called()  # no hands: the tab stays empty, quietly

    viewer.refresh_if_stale()  # back to the tab: nothing new
    _settle(qtbot)
    query.assert_called_once()

    viewer.mark_stale()  # an import stored hands
    viewer.refresh_if_stale()
    _settle(qtbot)
    assert query.call_count == 2


@patch("PySide6.QtWidgets.QMessageBox.exec")
def test_without_a_hero_nothing_is_queried_and_no_popup_shows(mock_exec, qtbot, db, conf, sql, monkeypatch) -> None:
    viewer = GuiGraphViewer(sql, conf, None, COLORS)
    viewer.filters = _filters(hero=False)
    query = MagicMock()
    monkeypatch.setattr(viewer, "getRingProfitGraph", query)

    _shown(qtbot, viewer)

    query.assert_not_called()
    mock_exec.assert_not_called()

    viewer.generateGraph(None)  # Refresh Graph pressed: the user is told why
    mock_exec.assert_called_once()


def test_the_tourney_graph_loads_on_first_open(qtbot, db, conf, sql, monkeypatch) -> None:
    viewer = GuiTourneyGraphViewer(sql, conf, None, COLORS)
    viewer.filters = _filters(hero=True)
    query = MagicMock(return_value=(None, ()))
    monkeypatch.setattr(viewer, "getData", query)

    _shown(qtbot, viewer)

    query.assert_called_once()


def test_the_session_viewer_loads_on_first_open(qtbot, db, conf, sql, monkeypatch) -> None:
    viewer = GuiSessionViewer(conf, sql, None, None, COLORS)
    viewer.filters = _filters(hero=True)
    start_query = MagicMock()
    monkeypatch.setattr(viewer, "createStatsPane", start_query)

    _shown(qtbot, viewer)

    start_query.assert_called_once()


@patch("PySide6.QtWidgets.QMessageBox.exec")
def test_a_session_query_failing_after_the_load_is_retried_on_the_next_show(mock_exec, qtbot, db, conf, sql) -> None:
    """The worker fails once refreshStats has returned: the next show must load again."""
    viewer = GuiSessionViewer(conf, sql, None, None, COLORS)
    viewer.filters = _filters(hero=True)
    viewer.filters.display = {}
    viewer.filters.get_limits_where_clause.return_value = ""
    with patch("fpdb_3_legacy.GuiSessionViewer.DbWorker") as worker_class:
        _shown(qtbot, viewer)
        assert not viewer._auto_load.stale
        on_error = worker_class.return_value.error.connect.call_args.args[0]
        on_error("database went away")

        assert viewer._auto_load.stale
        mock_exec.assert_not_called()
        viewer.refresh_if_stale()  # back to the tab
        _settle(qtbot)
        assert worker_class.call_count == 2


@patch("PySide6.QtWidgets.QMessageBox.exec")
def test_an_empty_session_answer_after_an_automatic_load_stays_quiet(mock_exec, db, conf, sql) -> None:
    """The worker answers once the automatic load has returned: the query remembers it."""
    viewer = GuiSessionViewer(conf, sql, None, None, COLORS)
    viewer.filters = _filters(hero=True)
    viewer.filters.display = {}
    viewer.filters.get_limits_where_clause.return_value = ""
    try:
        with patch("fpdb_3_legacy.GuiSessionViewer.DbWorker") as worker_class:
            with gui_empty_state.automatic_load(viewer):
                viewer.createStatsPane(MagicMock(), viewer.filters.mark_applied(), [8], [2], ["holdem"], ["USD"], ["All"], None)
            on_finished = worker_class.return_value.finished.connect.call_args.args[0]
            on_finished("sessionStats", [], [])
        mock_exec.assert_not_called()
    finally:
        viewer.deleteLater()


def test_tourney_player_stats_load_on_first_open(qtbot, db, conf, sql) -> None:
    viewer = GuiTourneyPlayerStats(conf, db, sql, None)
    viewer.filters = _filters(hero=True)
    viewer._load = MagicMock(return_value=None)  # type: ignore[method-assign]

    _shown(qtbot, viewer)

    viewer._load.assert_called_once()
