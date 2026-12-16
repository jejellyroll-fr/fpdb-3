"""The Hand Viewer's chips follow what is on screen, not what was attempted (#951)."""

# pylint: disable=protected-access  # the tests replace the page rebuild and the sort

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture
def viewer(monkeypatch):
    if QApplication.instance() is None:
        QApplication([])
    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    conf = MagicMock()
    conf.get_db_parameters.return_value = {"db-backend": "sqlite", "db-server": "sqlite", "db-database": ":memory:"}
    with patch("fpdb_3_legacy.Database.Database", return_value=MagicMock()):
        widget = GuiHandViewer(conf, MagicMock(), None)
    widget.filters = MagicMock()
    widget.filters.getDates.return_value = ("2020-01-01", "2020-12-31")
    monkeypatch.setattr(widget, "_apply_sort", lambda ids: ids)
    monkeypatch.setattr(widget, "get_hand_ids_from_date_range", lambda _start, _end: [1, 2])
    yield widget
    widget.deleteLater()


def test_the_chips_are_set_only_by_a_load_that_went_through(viewer, monkeypatch) -> None:
    """The load freezes its request first; only a reload that went through is published."""
    monkeypatch.setattr(viewer, "reload_hands", lambda _ids: False)  # aborted: the old hands stay
    viewer.loadHands(False)
    request = viewer.filters.mark_applied.return_value
    viewer.filters.mark_applied.assert_called_once()
    viewer.filters.mark_displayed.assert_not_called()
    viewer.filters.mark_cancelled.assert_called_once_with(request)

    viewer.filters.reset_mock()
    monkeypatch.setattr(viewer, "reload_hands", lambda _ids: True)
    viewer.loadHands(False)
    viewer.filters.mark_displayed.assert_called_once_with(viewer.filters.mark_applied.return_value)
    viewer.filters.mark_cancelled.assert_not_called()


def test_a_selection_sent_by_another_tab_clears_the_chips(viewer, monkeypatch) -> None:
    monkeypatch.setattr(viewer, "_show_page", lambda *_args: True)

    viewer.reload_hands([1, 2], external_hand_selection=True)
    viewer.filters.clear_applied.assert_called_once()

    viewer.filters.reset_mock()
    viewer.reload_hands([1, 2])  # the viewer's own load keeps what the sidebar describes
    viewer.filters.clear_applied.assert_not_called()


def test_an_aborted_external_selection_keeps_the_chips(viewer, monkeypatch) -> None:
    monkeypatch.setattr(viewer, "_show_page", lambda *_args: False)
    viewer.reload_hands([1, 2], external_hand_selection=True)
    viewer.filters.clear_applied.assert_not_called()


def test_an_empty_external_selection_clears_the_chips_too(viewer, monkeypatch) -> None:
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.gui_empty_state.show_no_data", lambda *_a, **_k: None)
    viewer.reload_hands([], external_hand_selection=True)
    viewer.filters.clear_applied.assert_called_once()
