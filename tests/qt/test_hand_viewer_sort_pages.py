"""A header click sorts every loaded hand of a real Hand Viewer, across its pages (#941)."""

# pylint: disable=protected-access  # the tests drive the header handler and row selection

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtGui import QStandardItem
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.hand_viewer_sort import SortKeys

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

IDS = list(range(1001, 1251))  # three pages of 100


def _net(hand_id: int) -> int:
    return (hand_id * 37) % 251 - 125


def _keys(hand_ids) -> dict[int, SortKeys]:
    return {
        hand_id: SortKeys(
            date=str(hand_id),
            stakes=10,
            players=6,
            position=2,
            start_cards=0,
            won=0,
            bet=0,
            net=_net(hand_id),
            pot=hand_id % 7,
            rake=0,
            hand_id=hand_id,
            site_hand_no=hand_id,
            splash=0,
        )
        for hand_id in hand_ids
    }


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
    widget.filters.getCards.return_value = {}
    widget.importhand = lambda hand_id: SimpleNamespace(id=hand_id)
    reads = []

    def fetch_sort_rows(_cursor, _query, _placeholder, hand_ids):
        reads.append(len(hand_ids))
        return {hand_id: [] for hand_id in hand_ids}

    def add_row(hand_id, _hand) -> None:
        row = [QStandardItem("") for _column in range(len(widget.colnum))]
        row[widget.colnum["HandId"]] = QStandardItem(str(hand_id))
        row[widget.colnum["Flags"]] = QStandardItem(f"{hand_id % 3}")
        widget.model.appendRow(row)

    monkeypatch.setattr(widget, "addHandRow", add_row)
    # The database read and the hero rule are tested on their own (test_hand_viewer_sort).
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.fetch_sort_rows", fetch_sort_rows)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.build_sort_keys", lambda rows, _hero_for: _keys(rows))
    widget.sort_reads = reads
    widget.reload_hands(IDS)
    yield widget
    widget.deleteLater()


def _shown(widget) -> list[int]:
    column = widget.colnum["HandId"]
    return [int(widget.filterModel.index(row, column).data()) for row in range(widget.filterModel.rowCount())]


def test_sorting_by_net_orders_every_page(viewer) -> None:
    assert viewer.sort_hands("Net", descending=True)

    by_net = sorted(IDS, key=_net, reverse=True)
    assert _shown(viewer) == by_net[:100]
    viewer.next_page()
    assert _shown(viewer) == by_net[100:200]
    viewer.next_page()
    assert _shown(viewer) == by_net[200:]


def test_header_clicks_go_ascending_then_descending(viewer) -> None:
    net = viewer.colnum["Net"]

    viewer._header_clicked(net)
    assert _shown(viewer)[0] == min(IDS, key=_net)
    viewer._header_clicked(net)
    assert _shown(viewer)[0] == max(IDS, key=_net)
    assert (viewer._sort_column, viewer._sort_descending) == ("Net", True)


def test_the_selected_hand_stays_selected_on_its_new_page(viewer) -> None:
    by_net = sorted(IDS, key=_net, reverse=True)
    # On the first page now, on the second once sorted.
    target = next(hand_id for hand_id in IDS[:100] if 100 <= by_net.index(hand_id) < 200)
    assert viewer._select_hand_row(target)

    viewer.sort_hands("Net", descending=True)

    assert viewer.page == 1
    selected = viewer.view.selectionModel().selectedRows(viewer.colnum["HandId"])
    assert [int(index.data()) for index in selected] == [target]


def test_the_replayer_gets_the_displayed_order(viewer) -> None:
    viewer.sort_hands("Net", descending=True)

    assert viewer.displayed_hand_ids() == sorted(IDS, key=_net, reverse=True)


def test_a_column_with_no_stored_value_sorts_the_page_and_says_so(viewer) -> None:
    before = list(viewer.all_handids)

    viewer._header_clicked(viewer.colnum["Flags"])

    assert viewer.all_handids == before
    flags = [int(viewer.filterModel.index(row, viewer.colnum["Flags"]).data()) for row in range(100)]
    assert flags == sorted(flags)
    assert "current page only" in viewer.hand_search_status.text()
    # The replayer follows the rows on screen for this page, the list for the rest.
    displayed = viewer.displayed_hand_ids()
    assert displayed[:100] == _shown(viewer)
    assert displayed[100:] == before[100:]


def test_a_new_load_keeps_the_sort_and_reads_its_values_again(viewer) -> None:
    viewer.sort_hands("Total Pot", descending=False)
    reads = len(viewer.sort_reads)

    viewer.reload_hands(IDS[:120])

    assert len(viewer.sort_reads) == reads + 1
    assert _shown(viewer) == sorted(IDS[:120], key=lambda hand_id: (hand_id % 7, hand_id))[:100]


def test_sorting_again_reuses_the_values_read(viewer) -> None:
    viewer.sort_hands("Net", descending=True)
    reads = len(viewer.sort_reads)

    viewer.sort_hands("Total Pot", descending=True)

    assert len(viewer.sort_reads) == reads


def test_a_refresh_after_an_import_keeps_the_sort(viewer, monkeypatch) -> None:
    """refresh_if_stale reloads through the same sort as a load (Codex review on #953)."""
    viewer.sort_hands("Net", descending=True)
    reads = len(viewer.sort_reads)
    imported = [*IDS, 1300]
    monkeypatch.setattr(viewer, "get_hand_ids_from_date_range", lambda _start, _end: list(reversed(imported)))
    viewer._stale = True

    assert viewer.refresh_if_stale()

    assert len(viewer.sort_reads) == reads + 1  # the values are read again
    assert _shown(viewer) == sorted(imported, key=_net, reverse=True)[:100]
