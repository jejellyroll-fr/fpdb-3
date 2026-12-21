"""Navigating the Tourney Stats tab: views, drill-down, breadcrumb, search, hands."""

from __future__ import annotations

import gc
import weakref
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QWidget

from fpdb_3_legacy import GuiTourneyPlayerStats as module
from fpdb_3_legacy.tourney_results import BY_BUYIN, BY_DATE, BY_DESCRIPTION, BY_TOURNAMENT, TourneyResult

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class _Filters(QWidget):
    def registerButton2Name(self, *_args) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Filters API
        pass

    def registerButton2Callback(self, *_args) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Filters API
        pass

    def create_active_bar(self, *_args, **_kwargs) -> QWidget:
        return QWidget()

    def mark_applied(self) -> None:
        pass

    def build_sidebar(self) -> QWidget:
        return QWidget()


def _result(tourney_id: int, tourney_type_id: int, prize: float | None, day: int) -> TourneyResult:
    return TourneyResult(
        tourney_id=tourney_id,
        tourney_no=1000 + tourney_id,
        tourney_type_id=tourney_type_id,
        player_id=7,
        player_name="alice",
        site="Winamax",
        currency="EUR",
        buy_in=0.23 if tourney_type_id == 1 else 0.45,
        fee=0.02 if tourney_type_id == 1 else 0.05,
        prize=prize,
        bounties=0.0,
        finish=1 if prize else 3,
        max_seats=3,
        speed="Hyper" if tourney_type_id == 1 else "Normal",
        category="holdem",
        limit_type="nl",
        sng=True,
        hands=10 if tourney_id != 4 else 0,
        start=datetime(2026, 6, day, 12, tourney_id),
    )


RESULTS = [
    _result(1, 1, 0.75, 20),
    _result(2, 1, 0.0, 20),
    _result(3, 1, 0.75, 21),
    _result(4, 2, None, 21),
]


@pytest.fixture
def tab(qtbot):
    with patch.object(module.Filters, "Filters", lambda *_a, **_k: _Filters()):
        page = module.GuiTourneyPlayerStats(MagicMock(), MagicMock(), MagicMock(), None)
    qtbot.addWidget(page)
    page._grid_descriptors = []
    page._descriptor_specs = []
    page.results = list(RESULTS)
    page._render()
    page.resize(1200, 800)
    page.show()
    yield page
    page.close()
    page.deleteLater()


def _column(page, key: str) -> int:
    return next(index for index, column in enumerate(page._columns) if column.key == key)


def _texts(page, key: str) -> list[str]:
    column = _column(page, key)
    return [page.proxy.index(row, column).data() for row in range(page.proxy.rowCount())]


def test_the_page_opens_on_the_descriptions_with_the_overview(tab) -> None:
    assert tab.group_mode == BY_DESCRIPTION
    assert tab.proxy.rowCount() == 2
    assert tab.card_count.value.text() == "4"
    assert tab.card_count.note.isVisibleTo(tab)  # one tournament has no result
    assert tab.card_net.value.property("tone") == "up"
    assert not tab.breadcrumb_bar.isVisibleTo(tab)
    # The type whose only tournament has no result shows no money, not a lost buy-in.
    assert "–" in _texts(tab, "net")


def test_the_applied_filter_bar_stays_visible_on_the_placeholder(tab) -> None:
    """With the sidebar collapsed, the bar's "Show filters" button is the way back to the filters (#951)."""
    tab._show_placeholder("No tournament matches these filters.")
    assert tab._pages.currentIndex() == 0
    assert not tab._pages.isAncestorOf(tab.active_filters), "the bar must not live in a page the placeholder hides"
    assert tab.active_filters.isVisibleTo(tab)


def test_double_clicking_a_description_lists_its_tournaments_in_place(tab) -> None:
    hyper = next(row for row in range(tab.proxy.rowCount()) if tab._key_at(tab.proxy.index(row, 0))[0] == 1)

    tab._on_row_activated(tab.proxy.index(hyper, 0))

    assert tab.group_mode == BY_TOURNAMENT
    assert tab.proxy.rowCount() == 3
    assert tab.breadcrumb_bar.isVisibleTo(tab)
    assert tab.card_count.value.text() == "3"
    assert not tab.card_count.note.isVisibleTo(tab)
    # Newest first.
    assert _texts(tab, "tourney_no")[0] == "1003"


def test_back_returns_to_the_group_it_came_from(tab) -> None:
    key = tab._key_at(tab.proxy.index(0, 0))
    tab.drill_into(key)

    tab.go_back()

    assert tab.group_mode == BY_DESCRIPTION
    assert tab._selected_key() == key
    assert not tab.breadcrumb_bar.isVisibleTo(tab)


def test_views_regroup_within_the_drill_down_and_the_breadcrumb_clears_it(tab) -> None:
    tab.drill_into((1, 7))
    tab.set_group_mode(BY_DATE)
    assert tab.proxy.rowCount() == 2  # the 20th and the 21st

    tab.drill_into(tab._key_at(tab.proxy.index(0, 0)))
    assert len(tab._scopes) == 2

    tab._on_breadcrumb_link("0")
    assert tab._scopes == []
    assert tab.group_mode == BY_DESCRIPTION
    assert tab.card_count.value.text() == "4"


def test_buy_in_levels_sort_by_amount(tab) -> None:
    tab.set_group_mode(BY_BUYIN)
    tab.table.sortByColumn(0, module.Qt.SortOrder.AscendingOrder)

    assert [tab._key_at(tab.proxy.index(row, 0)) for row in range(tab.proxy.rowCount())] == [
        ("EUR", 0.25),
        ("EUR", 0.5),
    ]


def test_the_search_filters_rows_and_says_so(tab) -> None:
    tab.set_group_mode(BY_TOURNAMENT)
    tab.search_edit.setText("1002")
    tab._apply_search()

    assert tab.proxy.rowCount() == 1
    assert "1" in tab.totals_label.text() and "4" in tab.totals_label.text()


def test_a_tournament_opens_its_hands_and_one_without_hands_cannot(tab) -> None:
    tab.set_group_mode(BY_TOURNAMENT)
    opened = []
    tab._open_tourney_hands = lambda tourney_id, tourney_no: opened.append(tourney_id)

    for row in range(tab.proxy.rowCount()):
        index = tab.proxy.index(row, 0)
        tab.table.setCurrentIndex(index)
        tab.table.selectRow(row)
        if tab._key_at(index)[0] == 4:
            assert not tab.open_hands_button.isEnabled()
        else:
            assert tab.open_hands_button.isEnabled()

    tab._on_row_activated(tab.proxy.index(0, 0))
    assert len(opened) == 1


def test_a_hidden_column_stays_hidden_across_views(tab) -> None:
    cashes = _column(tab, "cashes")
    tab._set_column_shown(cashes, "cashes", False)

    tab.set_group_mode(BY_DATE)

    assert tab.table.isColumnHidden(_column(tab, "cashes"))


def test_a_re_entered_tournament_adds_its_entries_up(tab) -> None:
    """Codex (#858): each entry is its own TourneysPlayers row; showing the first hid the others."""
    first = _result(5, 1, 0.0, 22)
    second = TourneyResult(**{**first.__dict__, "prize": 1.00, "finish": 1})
    tab.results = [first, second]
    tab.set_group_mode(BY_TOURNAMENT)
    tab._render()

    assert tab.proxy.rowCount() == 1
    assert _texts(tab, "buyin")[0].endswith("×2")
    assert _texts(tab, "finish") == ["1"]
    # Two 0.25 entries and a 1.00 prize.
    assert tab.proxy.index(0, _column(tab, "net")).data(module._SORT_ROLE) == pytest.approx(0.50)


def test_player_stats_only_show_where_they_describe_the_row(tab) -> None:
    """Codex (#858): stats over a whole type must not stand for a type narrowed to one date."""
    tab._descriptor_specs = [["vpip", True, "VPIP", 1.0, "%s", "str"]]
    tab._descriptor_values = {(1, 7): ["25.0"], (2, 7): ["30.0"]}
    tab._render()
    vpip = _column(tab, "stat:0")
    assert not tab.table.isColumnHidden(vpip)

    tab.drill_into((1, 7))
    tab.set_group_mode(BY_DESCRIPTION)
    assert not tab.table.isColumnHidden(_column(tab, "stat:0"))

    tab.clear_scope()
    tab.set_group_mode(BY_DATE)
    tab.drill_into(tab._key_at(tab.proxy.index(0, 0)))
    tab.set_group_mode(BY_DESCRIPTION)
    assert tab.table.isColumnHidden(_column(tab, "stat:0"))
    # Not even through the header menu.
    tab._set_column_shown(_column(tab, "stat:0"), "stat:0", True)
    tab._render()
    assert tab.table.isColumnHidden(_column(tab, "stat:0"))


def test_a_drill_down_starts_unsearched_and_back_restores_the_search(tab) -> None:
    tab.set_group_mode(BY_BUYIN)
    tab.search_edit.setText("0.25")
    tab._apply_search()
    assert tab.proxy.rowCount() == 1

    # Its tournaments show the buy-in as 0.23+0.02: the level's search would hide them all.
    tab.drill_into(("EUR", 0.25))
    assert tab.search_edit.text() == ""
    assert tab.proxy.rowCount() == 3

    tab.go_back()
    assert tab.search_edit.text() == "0.25"
    assert tab.proxy.rowCount() == 1
    assert tab._selected_key() == ("EUR", 0.25)


def test_a_deferred_rerender_after_disposal_is_a_no_op(qtbot) -> None:  # pylint: disable=unused-argument  # qtbot guarantees the QApplication; the window is disposed manually below
    """A re-render armed by a theme switch must not crash once the window is gone (#1325).

    ``changeEvent`` arms ``_rerender_colors`` with a zero-delay timer on every
    palette or style change. The old guard (``if self.results``) reads a plain
    Python attribute, so it stays true after the C++ object is deleted and the
    deferred call crashed on the deleted table -- a contrast test running soon
    after another file's theme switch tripped it deterministically. The guard
    now asks shiboken whether the objects are still alive. ``qtbot`` is requested
    for the QApplication it guarantees, not for widget registration: the window
    is disposed manually below.
    """
    import shiboken6

    with patch.object(module.Filters, "Filters", lambda *_a, **_k: _Filters()):
        page = module.GuiTourneyPlayerStats(MagicMock(), MagicMock(), MagicMock(), None)
    page.results = list(RESULTS)
    shiboken6.delete(page)  # what Qt does to a closed tab's widgets
    assert not shiboken6.isValid(page)
    page._rerender_colors()  # must not raise on the disposed window


def test_a_deferred_theme_refresh_does_not_keep_a_disposed_page_alive(qtbot) -> None:  # pylint: disable=unused-argument  # qtbot guarantees the QApplication
    """The queued callback must not hold its page after the C++ widget is deleted (#1326)."""
    with patch.object(module.Filters, "Filters", lambda *_a, **_k: _Filters()):
        page = module.GuiTourneyPlayerStats(MagicMock(), MagicMock(), MagicMock(), None)
    page.results = list(RESULTS)
    page_ref = weakref.ref(page)

    page.changeEvent(QEvent(QEvent.Type.PaletteChange))
    shiboken6.delete(page)
    del page
    gc.collect()

    assert page_ref() is None, "the queued theme refresh retained the disposed page"
