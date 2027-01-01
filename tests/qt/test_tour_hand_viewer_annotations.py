"""The tournament Hand Viewer at parity with the cash one (#976).

The second viewer reaches parity by holding the first's components -- the
Annotations column, the review filter bar, the #1083 pickers and the shared
annotation actions -- and by filtering its population before it builds a row. These
tests pin that: the column is there and carries the star, the review filter narrows
the SQL rather than the rows, a tag tick is a draft, and the replayer follows the
order the table shows.
"""

# pylint: disable=protected-access,redefined-outer-name  # the viewer's own parts; pytest fixtures

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.hand_annotation_metadata import HandAnnotations
from fpdb_3_legacy.hand_annotation_model import HandTag
from fpdb_3_legacy.hand_review_filter import FILTER_REVIEWED, FILTER_TO_REVIEW
from fpdb_3_legacy.table_export import EXPORT_ROLE
from tests.qt.test_table_columns_and_export import _hand, _Layouts

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class _FakeFilters:  # pylint: disable=invalid-name  # the sidebar's own method names
    """Enough of the filter sidebar for a viewer that never queries through it."""

    def __init__(self) -> None:
        self.chips: list[Any] = []
        self.chips_bar: Any = None

    def registerButton1Name(self, _name: str) -> None:  # noqa: N802 - the caller's name
        return None

    def registerButton1Callback(self, _callback: Any) -> None:
        return None

    def registerCardsCallback(self, _callback: Any) -> None:
        return None

    def build_sidebar(self, *_args: Any, **_kwargs: Any) -> Any:
        from PySide6.QtWidgets import QWidget

        return QWidget()

    def create_active_bar(self, **_kwargs: Any) -> Any:
        from fpdb_3_legacy.active_filter_bar import ActiveFilterBar

        self.chips_bar = ActiveFilterBar()
        return self.chips_bar

    def get_hero_for_site(self, *_args: Any) -> str:
        return "alice"

    def getCards(self) -> dict:  # noqa: N802 - the sidebar's own name
        return {}

    def getDates(self) -> tuple[str, str]:  # noqa: N802 - the sidebar's own name
        return ("2000-01-01 00:00:00", "2100-01-01 00:00:00")

    def replace_placeholders_with_filter_values(self, query: str) -> str:
        return query

    def getTourneyCat(self) -> Any:  # noqa: N802 - the sidebar's own name
        return ()

    def getTourneyLim(self) -> Any:  # noqa: N802 - the sidebar's own name
        return ()

    def getTourneyBuyin(self) -> Any:  # noqa: N802 - the sidebar's own name
        return ()

    def mark_applied(self) -> Any:
        return MagicMock(name="request")

    def mark_displayed(self, _request: Any) -> None:
        return None

    def mark_cancelled(self, _request: Any) -> None:
        return None


class _RecordingCursor:
    """A cursor that says what SQL ran, and answers with no rows."""

    def __init__(self, statements: list[tuple[str, Any]]) -> None:
        self.statements = statements

    def execute(self, statement: str, params: Any = ()) -> None:
        self.statements.append((statement, params))

    def fetchall(self) -> list[Any]:
        return []


@pytest.fixture
def viewer(qtbot):
    from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

    conf = MagicMock()
    layouts = _Layouts()
    conf.get_table_layout = layouts.get_table_layout
    conf.set_table_layout = layouts.set_table_layout
    with (
        patch("fpdb_3_legacy.GuiTourHandViewer.Database.Database", return_value=MagicMock()),
        patch("fpdb_3_legacy.GuiTourHandViewer.Filters.Filters", side_effect=lambda *_a, **_k: _FakeFilters()),
    ):
        widget = TourHandViewer(conf, MagicMock(), None)
    qtbot.addWidget(widget)
    widget.filters = _FakeFilters()
    widget.hands = {}
    return widget


def _row(viewer, hand_id: int) -> None:
    viewer.hands[hand_id] = _hand()
    viewer.addHandRow(hand_id, viewer.hands[hand_id])


def _annotations(hand_id: int, *, tags: tuple[HandTag, ...] = ()) -> HandAnnotations:
    return HandAnnotations(hand_id=hand_id, tags=tags, has_note=False, review_status="reviewed")


def test_the_annotations_column_is_there_and_carries_the_star(viewer) -> None:
    """A tournament hand has no Flags column, so the star lives here, always (#976)."""
    column = viewer.colnum["Annotations"]
    assert viewer.model.headerData(column, Qt.Orientation.Horizontal) == "Annotations"
    viewer.annotation_column.annotations = {42: _annotations(42)}
    _row(viewer, 42)

    item = viewer.model.item(0, column)
    assert item is not None
    assert not item.data(Qt.ItemDataRole.DecorationRole).isNull(), "the cell is drawn, not left empty"
    assert item.data(EXPORT_ROLE) == "\u2605", "a copy carries the favorite mark"
    assert "Favorite" in item.toolTip() and "Reviewed" in item.toolTip()


def test_a_hand_with_no_bookmark_says_nothing_and_exports_nothing(viewer) -> None:
    column = viewer.colnum["Annotations"]
    _row(viewer, 42)

    item = viewer.model.item(0, column)
    assert item.data(EXPORT_ROLE) == ""
    assert not item.toolTip()


def test_the_review_filter_narrows_the_query_before_a_row_is_built(viewer) -> None:
    """The population is what the SQL describes, not what the rows happen to hold (#976)."""
    statements: list[tuple[str, Any]] = []
    viewer.db.sql = MagicMock()
    viewer.db.sql.query = {"tourneyHandsInRangeSessionFilter": "SELECT h.id FROM Hands h, Gametypes gt"}
    viewer.db.get_cursor = lambda: _RecordingCursor(statements)
    viewer.review_filter.edit_tags([7])
    viewer.review_filter.edit_state(FILTER_TO_REVIEW)
    viewer.review_filter.apply()

    viewer.get_hand_ids_from_date_range("2000-01-01 00:00:00", "2100-01-01 00:00:00")

    assert statements, "the population was not read"
    sql, params = statements[-1]
    assert "HandBookmarkTags" in sql, "the tag filter narrowing is in the query, not applied to rows"
    assert "reviewStatus" in sql, "the review state is a condition of the query"
    assert params == ("unreviewed", 7)


def test_choosing_a_state_reads_the_population_once(viewer, monkeypatch) -> None:
    loads: list[int] = []
    monkeypatch.setattr(viewer, "loadHands", lambda _state: loads.append(1))

    viewer.review_bar.buttons[FILTER_REVIEWED].click()

    assert loads == [1]
    assert viewer.review_filter.applied.state == FILTER_REVIEWED


def test_a_tag_tick_is_a_draft_and_the_list_closing_reads_the_population_once(viewer, monkeypatch) -> None:
    """Editing a draft must not fire a reload for every tick (#951)."""
    loads: list[int] = []
    monkeypatch.setattr(viewer, "loadHands", lambda _state: loads.append(1))

    viewer._tag_filter_toggled(3, True)
    viewer._tag_filter_toggled(4, True)
    viewer._tag_filter_toggled(5, True)

    assert not loads, f"three ticks read the population {len(loads)} times"
    assert viewer.review_filter.applied.tag_ids == ()
    assert viewer.review_filter.draft.tag_ids == (3, 4, 5)

    viewer._tag_filter_popup_changed(False)

    assert loads == [1]
    assert viewer.review_filter.applied.tag_ids == (3, 4, 5)


def test_clearing_the_tags_applies_at_once_without_waiting_for_the_list(viewer, monkeypatch) -> None:
    loads: list[int] = []
    viewer.review_filter.edit_tags([3])
    viewer.review_filter.apply()
    monkeypatch.setattr(viewer, "loadHands", lambda _state: loads.append(1))

    viewer._clear_tag_filter()

    assert loads == [1], "the wider population must be read, not shown as the narrowed rows"
    assert viewer.review_filter.applied.tag_ids == ()


def test_the_replayer_follows_the_order_the_table_shows(viewer) -> None:
    """Sorting the table reorders the rows: Up and Down must walk that order (#941, #976)."""
    for hand_id in (11, 22, 33):
        _row(viewer, hand_id)
    viewer.view.sortByColumn(viewer.colnum["HandId"], Qt.SortOrder.AscendingOrder)
    displayed = viewer.displayed_hand_ids()
    replayer = MagicMock(name="replayer")
    replayer.handlist = []
    viewer.replayer = replayer

    viewer._replay_hand_id(displayed[-1])

    assert replayer.handlist == displayed, "the replayer's list is the table's order"
    assert replayer.play_hand.call_args.args == (len(displayed) - 1,)


def test_the_menu_offers_the_shared_annotation_actions(viewer) -> None:
    """Tags for any hand, then the note and review a favorite holds: one implementation (#976)."""
    from PySide6.QtWidgets import QMenu

    menu = QMenu()
    viewer.annotation_column.annotations = {(42): _annotations(42)}
    _row(viewer, 42)

    viewer._add_annotation_actions(menu, 42)

    labels = [action.text() for action in menu.actions()]
    assert "Edit tags…" in labels
    assert "Edit note…" in labels
    assert "Mark as to review" in labels


def test_the_filter_picker_opens_the_tag_list(viewer, monkeypatch) -> None:
    """The filter picker shows Manage tags, so the action must do something (#1167)."""
    managed: list[int] = []
    monkeypatch.setattr(viewer.annotations, "manage_tags", lambda *_a, **_k: managed.append(1))
    # The steps the fix adds; raising=False keeps this test about the signal, not them.
    monkeypatch.setattr(viewer, "_forget_deleted_tags", lambda: False, raising=False)
    monkeypatch.setattr(viewer, "_reload_page_annotations", lambda: None, raising=False)
    monkeypatch.setattr(viewer, "_refresh_tag_filter", lambda: None, raising=False)

    viewer.flag_tags.manageRequested.emit()

    assert managed == [1], "the filter picker's Manage tags button is not connected"


def test_renaming_a_tag_reads_the_page_again_instead_of_repainting_it(viewer, monkeypatch) -> None:
    """A rename changes what the rows say: the cached copy would keep the old name (#1167)."""
    reloads: list[list[int]] = []
    monkeypatch.setattr(viewer.annotation_column, "reload_page", lambda ids: reloads.append(list(ids)))
    monkeypatch.setattr(viewer.annotations, "manage_tags", lambda *_a, **_k: None)
    monkeypatch.setattr(viewer, "_forget_deleted_tags", lambda: False, raising=False)
    monkeypatch.setattr(viewer, "_refresh_tag_filter", lambda: None, raising=False)
    _row(viewer, 42)

    viewer.manage_tags()

    assert reloads == [[42]], "the page metadata was repainted, not re-read"


def test_deleting_a_tag_the_filter_uses_drops_it_and_reads_the_population(viewer, monkeypatch) -> None:
    """A deleted tag cannot narrow anything: the filter forgets it and the rows follow (#1167)."""
    viewer.review_filter.edit_tags([7, 8])
    viewer.review_filter.apply()
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiTourHandViewer.HandBookmarkRepository",
        lambda _db: MagicMock(list_tags=lambda: [HandTag(id=7, name="studied", color=None, description=None)]),
    )
    loads: list[int] = []
    monkeypatch.setattr(viewer, "loadHands", lambda _state: loads.append(1))
    monkeypatch.setattr(viewer.annotations, "manage_tags", lambda *_a, **_k: None)
    monkeypatch.setattr(viewer, "_reload_page_annotations", lambda: None, raising=False)
    monkeypatch.setattr(viewer, "_refresh_tag_filter", lambda: None, raising=False)

    viewer.manage_tags()

    assert viewer.review_filter.applied.tag_ids == (7,)
    assert viewer.review_filter.draft.tag_ids == (7,)
    assert loads == [1], "the narrowed rows stayed on screen under a filter that lost a tag"


def test_deletion_does_not_apply_an_unfinished_tag_edit(viewer, monkeypatch) -> None:
    viewer.review_filter.edit_tags([7, 8])
    viewer.review_filter.apply()
    viewer.review_filter.edit_tags([9])
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiTourHandViewer.HandBookmarkRepository",
        lambda _db: MagicMock(list_tags=lambda: [HandTag(id=7, name="a", color=None, description=None),
                                               HandTag(id=9, name="b", color=None, description=None)]),
    )
    assert viewer._forget_deleted_tags()
    assert viewer.review_filter.applied.tag_ids == (7,)
    assert viewer.review_filter.draft.tag_ids == (9,)
    assert viewer.review_filter.pending


def test_failed_tag_catalogue_read_keeps_both_filters(viewer, monkeypatch) -> None:
    viewer.review_filter.edit_tags([7])
    viewer.review_filter.apply()
    repository = MagicMock()
    repository.list_tags.side_effect = RuntimeError("unavailable")
    monkeypatch.setattr("fpdb_3_legacy.GuiTourHandViewer.HandBookmarkRepository", lambda _db: repository)
    assert not viewer._forget_deleted_tags()
    assert viewer.review_filter.applied.tag_ids == (7,)
    viewer.db.rollback.assert_called_once()


def test_an_edit_in_the_replayer_refreshes_the_row_and_the_population(viewer, monkeypatch) -> None:
    """A tag or a favourite changed in the replayer is the annotation this viewer draws (#1167)."""
    from PySide6.QtCore import QObject, Signal

    class _FakeReplayer(QObject):
        hand_changed = Signal(int)
        chip_graph_requested = Signal()
        annotations_changed = Signal(int)

        def __init__(self) -> None:
            super().__init__()
            self.handlist: list[int] = []

        def isVisible(self) -> bool:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
            return True

        def play_hand(self, _index: int) -> None:
            return None

        def raise_(self) -> None:
            return None

        def activateWindow(self) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
            return None

    _row(viewer, 42)
    refreshed: list[list[int]] = []
    loads: list[int] = []
    monkeypatch.setattr("fpdb_3_legacy.GuiTourHandViewer.GuiReplayer.GuiReplayer", lambda *_a, **_k: _FakeReplayer())
    monkeypatch.setattr(viewer, "_annotation_refreshed", lambda hands: refreshed.append(list(hands)))
    monkeypatch.setattr(viewer, "loadHands", lambda _state: loads.append(1))
    monkeypatch.setattr(viewer, "_chip_series", lambda *_a, **_k: None)
    monkeypatch.setattr(viewer, "_show_chip_series", lambda *_a, **_k: None)
    # A modal box would hang the run: fail loudly instead.
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiTourHandViewer.QMessageBox.critical",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("the replayer did not open")),
    )
    viewer.review_filter.edit_state(FILTER_TO_REVIEW)
    viewer.review_filter.apply()
    viewer.view.selectRow(0)

    viewer.row_activated(viewer.filterModel.index(0, viewer.colnum["HandId"]))
    viewer.replayer.annotations_changed.emit(42)

    assert refreshed == [[42]], "the replayer's annotation edit never reached the table"
    assert loads == [1], "the review-filter population was not read again"
