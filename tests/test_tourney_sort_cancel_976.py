"""A failed tournament sort must leave the displayed sort and next click intact."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer


def test_failed_sort_read_reports_failure_to_filter_bar():
    filters = MagicMock()
    viewer = SimpleNamespace(
        filters=filters,
        _loading_page=False,
        _ordered_tourney_ids=MagicMock(return_value=None),
        get_hand_ids_from_date_range=MagicMock(return_value=[1, 2]),
    )
    viewer.reload_hands = lambda ids: TourHandViewer.reload_hands(viewer, ids)
    TourHandViewer.loadHands(viewer, None)
    filters.mark_failed.assert_called_once_with(filters.mark_applied.return_value)
    filters.mark_cancelled.assert_not_called()
    filters.mark_displayed.assert_not_called()


@pytest.mark.parametrize("failure", ["sort", "filter", "empty", "cancelled_page", "busy", "exception"])
def test_failed_sort_preserves_the_previous_sort(failure):
    viewer = SimpleNamespace(
        _loading_page=failure == "busy", _sort_column="HandId", _sort_descending=True,
        colnum={"HandId": 0, "Total Pot": 1}, all_handids=[3, 2, 1], _base_handids=[3, 2, 1],
        page_size=2, hands={}, view=MagicMock(), _select_hand_row=MagicMock(),
        _ordered_tourney_ids=MagicMock(return_value=[1, 2, 3]),
        _filter_tourney_cards=MagicMock(return_value=[1, 2, 3]), _show_tourney_page=MagicMock(return_value=True),
    )
    viewer.view.currentIndex().siblingAtColumn().data.return_value = None
    if failure == "sort":
        viewer._ordered_tourney_ids.return_value = None
    elif failure == "filter":
        viewer._filter_tourney_cards.return_value = None
    elif failure == "empty":
        viewer._filter_tourney_cards.return_value = []
    elif failure == "cancelled_page":
        viewer._show_tourney_page.return_value = False
    elif failure == "exception":
        viewer._show_tourney_page.side_effect = RuntimeError("synthetic failure")

    if failure == "exception":
        with pytest.raises(RuntimeError, match="synthetic failure"):
            TourHandViewer._sort_page_population(viewer, 1)
    else:
        TourHandViewer._sort_page_population(viewer, 1)
    assert (viewer._sort_column, viewer._sort_descending) == ("HandId", True)
    assert viewer.all_handids == viewer._base_handids == [3, 2, 1]
    viewer.view.horizontalHeader().setSortIndicator.assert_called_with(0, Qt.SortOrder.DescendingOrder)
    if failure == "busy":
        viewer._ordered_tourney_ids.assert_not_called()


@pytest.mark.qt
def test_cancelled_sort_keeps_real_viewer_page(qtbot, tmp_path, legacy_config, importer, fresh_db, monkeypatch):
    from tests.test_stars_room_boundaries_2163 import history
    from tools.hand_review_certification.harness import create_viewer, no_dialogs, no_empty_state

    source = tmp_path / "synthetic-tournament.txt"
    source.write_text("\n".join(
        history("PokerStars", number).replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        ) for number in (1001, 1002, 1003)
    ), encoding="utf-8")
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 3
    viewer, module = create_viewer("tournament", legacy_config, fresh_db, 2)
    qtbot.addWidget(viewer)
    monkeypatch.setattr(viewer.filters, "get_hero_for_site", lambda *_args: "Aster")
    with no_dialogs(module), no_empty_state(module):
        viewer.loadHands(None)
        viewer._sort_page_population(viewer.colnum["HandId"])
        viewer._sort_page_population(viewer.colnum["HandId"])
        before = (viewer._sort_column, viewer._sort_descending, list(viewer.all_handids), viewer.displayed_hand_ids())
        before_page = viewer.page
        with monkeypatch.context() as patch:
            def fail_preparation(*_args):
                raise RuntimeError("synthetic row preparation failure")

            patch.setattr(viewer, "_prepare_hand_row", fail_preparation)
            viewer._sort_page_population(viewer.colnum["Total Pot"])
        assert (viewer._sort_column, viewer._sort_descending, viewer.all_handids, viewer.displayed_hand_ids()) == before
        assert viewer.page == before_page
        header = viewer.view.horizontalHeader()
        assert header.sortIndicatorSection() == viewer.colnum["HandId"]
        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        monkeypatch.setattr(viewer, "_show_tourney_page", lambda *_args, **_kwargs: False)
        viewer._sort_page_population(viewer.colnum["Total Pot"])
        assert (viewer._sort_column, viewer._sort_descending, viewer.all_handids, viewer.displayed_hand_ids()) == before
