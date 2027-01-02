"""Opening the replayer from a hand viewer must not stall the window.

Two things caused it. Every double-click built a fresh GuiReplayer, and every
GuiReplayer opened its own Database -- a connection and its caches, built on
the GUI thread. So the fix has two halves, and each is checked here: an open
replayer is reused rather than rebuilt, and the replayer reads through the
caller's connection rather than opening one.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy import GuiReplayer as replayer_module
from fpdb_3_legacy.GuiHandViewer import GuiHandViewer
from fpdb_3_legacy.GuiReplayer import resolve_replayer_db
from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer


class TestResolveReplayerDb:
    def test_an_explicit_connection_is_used_as_is(self) -> None:
        handed_over = MagicMock()
        mainwin = MagicMock(db=MagicMock())

        assert resolve_replayer_db(MagicMock(), MagicMock(), mainwin, handed_over) is handed_over

    def test_the_main_window_connection_is_the_next_choice(self) -> None:
        mainwin = MagicMock()
        mainwin.db = MagicMock()

        assert resolve_replayer_db(MagicMock(), MagicMock(), mainwin, None) is mainwin.db

    def test_a_connection_is_opened_only_when_there_is_none_to_borrow(self, monkeypatch) -> None:
        # The expensive path, and the one the freeze came from: it must be
        # reached only when neither the caller nor the main window has one.
        opened = MagicMock()
        monkeypatch.setattr(replayer_module.Database, "Database", MagicMock(return_value=opened))
        mainwin = MagicMock()
        mainwin.db = None

        assert resolve_replayer_db(MagicMock(), MagicMock(), mainwin, None) is opened

    def test_a_main_window_without_a_db_attribute_falls_through(self, monkeypatch) -> None:
        opened = MagicMock()
        monkeypatch.setattr(replayer_module.Database, "Database", MagicMock(return_value=opened))

        class Bare:
            pass

        assert resolve_replayer_db(MagicMock(), MagicMock(), Bare(), None) is opened


def _viewer(cls):
    """A viewer with just the attributes row_activated reads."""
    viewer = cls.__new__(cls)
    viewer.hands = {101: MagicMock(), 102: MagicMock()}
    viewer.all_handids = [102, 101]
    viewer.colnum = {"HandId": 0}
    viewer.config = MagicMock()
    viewer.sql = MagicMock()
    viewer.main_window = MagicMock()
    viewer.db = MagicMock()
    if cls is TourHandViewer:
        viewer.chip_graph_window = None
        viewer._chip_tourney = None
        viewer._chip_hands = frozenset((101, 102))
        viewer.page = 0
        viewer.page_size = 100
        # It reads the order from its table: 102 on the first row, then 101.
        viewer.filterModel = MagicMock()
        viewer.filterModel.rowCount.return_value = 2
        viewer.filterModel.index.side_effect = lambda row, _column: MagicMock(
            data=MagicMock(return_value=str([102, 101][row]))
        )
    return viewer


def _index_for(hand_id: int):
    index = MagicMock()
    sibling = MagicMock()
    sibling.data.return_value = str(hand_id)
    index.sibling.return_value = sibling
    return index


@pytest.mark.parametrize("viewer_cls", [GuiHandViewer, TourHandViewer])
class TestRowActivated:
    def test_an_open_replayer_is_reused(self, viewer_cls, monkeypatch) -> None:
        built = MagicMock()
        monkeypatch.setattr(replayer_module, "GuiReplayer", built)
        viewer = _viewer(viewer_cls)
        open_replayer = MagicMock()
        open_replayer.isVisible.return_value = True
        viewer.replayer = open_replayer

        viewer.row_activated(_index_for(102))

        built.assert_not_called()
        # Reused, pointed at the newly selected hand, and brought to the front.
        # Both viewers hand over the order they display (#941).
        expected = [102, 101]
        assert open_replayer.handlist == expected
        open_replayer.play_hand.assert_called_once_with(expected.index(102))
        open_replayer.raise_.assert_called_once()
        open_replayer.activateWindow.assert_called_once()

    def test_a_closed_replayer_is_rebuilt_on_the_shared_connection(self, viewer_cls, monkeypatch) -> None:
        built = MagicMock()
        monkeypatch.setattr(replayer_module, "GuiReplayer", built)
        viewer = _viewer(viewer_cls)
        closed = MagicMock()
        closed.isVisible.return_value = False
        viewer.replayer = closed

        viewer.row_activated(_index_for(101))

        built.assert_called_once()
        # The viewer's own connection is handed over rather than a new one opened.
        assert built.call_args.kwargs["db"] is viewer.db
        closed.play_hand.assert_not_called()
        built.return_value.play_hand.assert_called_once_with([102, 101].index(101))

    def test_the_first_open_builds_one(self, viewer_cls, monkeypatch) -> None:
        built = MagicMock()
        monkeypatch.setattr(replayer_module, "GuiReplayer", built)
        viewer = _viewer(viewer_cls)

        viewer.row_activated(_index_for(101))

        built.assert_called_once()
        assert built.call_args.kwargs["db"] is viewer.db


class TestChipGraphFollowsTheTournament:
    """The curves are those of the tournament on screen, whichever way the replayer got there (#1013)."""

    @staticmethod
    def _viewer_with(monkeypatch):
        viewer = _viewer(TourHandViewer)
        viewer.chip_graph_window = MagicMock()
        viewer.replayer = MagicMock()
        for hand, tour in zip(viewer.hands.values(), ("A", "B"), strict=True):
            hand.sitename, hand.tourneyId = "Site", tour
        series = {101: "curves of A", 102: "curves of B"}
        monkeypatch.setattr(viewer, "_chip_series", lambda hand_id=None: series[hand_id], raising=False)
        shown = []
        monkeypatch.setattr(viewer, "_show_chip_series", shown.append, raising=False)
        return viewer, shown

    def test_stepping_into_another_tournament_swaps_the_curves(self, monkeypatch) -> None:
        viewer, shown = self._viewer_with(monkeypatch)
        viewer._chip_tourney = ("Site", "A")

        viewer._follow_chip_graph(102)

        assert shown == ["curves of B"]
        viewer.chip_graph_window.set_active_hand.assert_called_once_with(102)

    def test_stepping_inside_the_tournament_only_moves_the_cursor(self, monkeypatch) -> None:
        viewer, shown = self._viewer_with(monkeypatch)
        viewer._chip_tourney = ("Site", "B")

        viewer._follow_chip_graph(102)

        assert not shown
        viewer.chip_graph_window.set_active_hand.assert_called_once_with(102)

    def test_a_replacement_replayer_goes_through_the_graph_sync(self, monkeypatch) -> None:
        monkeypatch.setattr(replayer_module, "GuiReplayer", MagicMock())
        viewer, shown = self._viewer_with(monkeypatch)
        viewer.replayer = None

        viewer.row_activated(_index_for(102))

        assert shown == ["curves of B"]


def test_a_hand_loaded_from_the_database_gets_its_tournament(monkeypatch) -> None:
    """``hand_factory`` leaves the tournament unset: the viewer reads it from Hands (#1013)."""
    loaded = MagicMock(tourneyId=None, sitename="Site")
    monkeypatch.setattr("fpdb_3_legacy.GuiTourHandViewer.Hand.hand_factory", lambda *_args: loaded)
    viewer = _viewer(TourHandViewer)
    viewer.filters = MagicMock()
    viewer.db.sql.query = {"placeholder": "?", "handTourneyId": "SELECT tourneyId FROM Hands WHERE id = %s"}
    cursor = MagicMock()
    viewer.db.get_cursor = MagicMock(return_value=cursor)
    cursor.fetchone.return_value = (77,)

    hand = viewer.importhand(101)

    assert hand.tourneyId == 77
    assert cursor.execute.call_args.args == ("SELECT tourneyId FROM Hands WHERE id = ?", (101,))
