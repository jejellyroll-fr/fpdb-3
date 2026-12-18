"""Tagging from the Hand Viewer through the controls a person really uses (#976, #977).

The picker of the Hand Viewer shows a *New tag* field like every other one, and for a
while nothing listened to it there: a name typed in it went nowhere, without a word.
These cases go through the widgets -- the field, its Add button, the check box of a
row, the context menu -- rather than the slots behind them, which is how that gap
stayed unseen.
"""

# ruff: noqa: F811  # the fixtures are imported, then named as parameters
# pylint: disable=protected-access,redefined-outer-name  # fixtures, and the menu's own entry point

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMenu

from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.hand_review_filter import FILTER_TO_REVIEW
from fpdb_3_legacy.tag_catalog import ID_ROLE
from tests.qt import test_tour_hand_viewer_annotations as tour
from tests.qt.test_hand_viewer_annotations import database, viewer  # noqa: F401  # pylint: disable=unused-import

tour_viewer = tour.viewer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def _open_picker(qtbot: Any, viewer: Any) -> Any:
    """Click the toolbar control and wait for its list."""
    viewer.show()
    qtbot.waitExposed(viewer)
    qtbot.mouseClick(viewer.row_tags, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: viewer.row_tags.popup_open)
    return viewer.row_tags.view()


def _tags(viewer: Any, hand_id: int) -> tuple[str, ...]:
    bookmark = HandBookmarkRepository(viewer.db).get(hand_id)
    return () if bookmark is None else tuple(bookmark.tags)


def _check(catalog: Any, name: str) -> None:
    """Toggle the row called ``name``, as its check box does."""
    for row in range(catalog.model.rowCount()):
        item = catalog.model.item(row)
        if item.text() == name and item.data(ID_ROLE) is not None:
            checked = item.checkState() == Qt.CheckState.Checked
            item.setCheckState(Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked)
            return
    raise AssertionError(f"{name!r} is not offered")


@pytest.mark.parametrize("with_button", [False, True], ids=["enter", "add button"])
def test_a_tag_typed_in_the_picker_is_created_and_put_on_the_selected_hand(qtbot, viewer, with_button) -> None:
    hand_id = viewer.hand_ids[0]
    viewer.reload_hands(viewer.hand_ids[:2])
    viewer.view.selectRow(0)
    catalog = _open_picker(qtbot, viewer)

    qtbot.keyClicks(catalog.new_tag, "river spot")
    if with_button:
        qtbot.mouseClick(catalog.add_button, Qt.MouseButton.LeftButton)
    else:
        qtbot.keyClick(catalog.new_tag, Qt.Key.Key_Return)

    assert _tags(viewer, hand_id) == ("river spot",)
    assert not _tags(viewer, viewer.hand_ids[1]), "only the selected hand is tagged"
    assert "river spot" in viewer.annotation_column.words(hand_id), "the row says it at once"
    checked = {tag.name for tag in catalog.tags() if tag.id in catalog.assigned()}
    assert checked == {"river spot"}, "the list offers the new tag, already set"
    assert catalog.new_tag.text() == "", "the field is ready for the next one"


def test_a_new_tag_reaches_every_selected_hand(qtbot, viewer) -> None:
    hands = viewer.hand_ids[:3]
    viewer.reload_hands(hands)
    viewer.view.selectAll()
    catalog = _open_picker(qtbot, viewer)

    qtbot.keyClicks(catalog.new_tag, "river spot")
    qtbot.keyClick(catalog.new_tag, Qt.Key.Key_Return)

    assert [_tags(viewer, hand_id) for hand_id in hands] == [("river spot",)] * 3


def test_a_refused_name_is_explained_and_tags_nothing(qtbot, viewer, monkeypatch) -> None:
    """A preset the person removed keeps its name reserved, so creating it again is refused."""
    hand_id = viewer.hand_ids[0]
    HandBookmarkRepository(viewer.db).delete_tag("Bluff")
    viewer.reload_hands([hand_id])
    viewer.view.selectRow(0)
    catalog = _open_picker(qtbot, viewer)
    said: list[str] = []
    monkeypatch.setattr("fpdb_3_legacy.hand_annotation_actions.QMessageBox.warning", lambda *a, **_k: said.append(a[2]))

    qtbot.keyClicks(catalog.new_tag, "bluff")
    qtbot.keyClick(catalog.new_tag, Qt.Key.Key_Return)

    assert len(said) == 1 and said[0], "the reason is shown, not swallowed"
    assert HandBookmarkRepository(viewer.db).get(hand_id) is None, "a refused name does not favorite the hand"
    assert catalog.new_tag.text() == "bluff", "what was typed can be corrected"


def test_the_context_menu_tags_the_hand_it_was_opened_on_with_nothing_selected(qtbot, viewer) -> None:
    hand_id = viewer.hand_ids[0]
    viewer.reload_hands(viewer.hand_ids[:2])
    viewer.view.clearSelection()
    viewer.show()
    qtbot.waitExposed(viewer)
    menu = QMenu()
    viewer._add_annotation_actions(menu, hand_id, QPoint(20, 20))

    menu.actions()[0].trigger()
    qtbot.waitUntil(lambda: viewer.row_tags.popup_open)
    catalog = viewer.row_tags.view()

    assert catalog.isEnabled(), "the list a menu opens must accept a click"
    _check(catalog, "Bluff")
    assert _tags(viewer, hand_id) == ("Bluff",)


def test_several_tags_fit_in_one_opening_with_a_review_filter_on(qtbot, viewer, monkeypatch) -> None:
    """A reload closes the list, so the one a tag asks for waits until the list is done."""
    hand_id = viewer.hand_ids[0]
    viewer.reload_hands([hand_id])
    viewer.view.selectRow(0)
    loads: list[bool] = []
    monkeypatch.setattr(viewer, "_favorite_filters_active", lambda: True)
    monkeypatch.setattr(viewer, "loadHands", lambda _state: loads.append(viewer.reload_hands([hand_id])))
    catalog = _open_picker(qtbot, viewer)

    _check(catalog, "Bluff")
    assert viewer.row_tags.popup_open and catalog.isEnabled(), "the open list stays usable"
    _check(catalog, "Study")
    assert set(_tags(viewer, hand_id)) == {"Bluff", "Study"}
    assert not loads

    viewer.row_tags.close_popup()
    qtbot.waitUntil(lambda: loads == [True])


def test_the_control_follows_the_selection_after_a_reload(viewer) -> None:
    viewer.reload_hands(viewer.hand_ids[:2])
    viewer.reload_hands(viewer.hand_ids[:2])
    assert not viewer.row_tags.isEnabled()
    viewer.view.selectRow(1)
    assert viewer.row_tags.isEnabled()


# -- the tournament viewer, over the same stored hands ---------------------


@pytest.fixture
def tournament(request, database) -> Any:
    """The tournament viewer showing two stored hands."""
    cursor = database.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    shown = [int(row[0]) for row in cursor.fetchall()][:2]
    widget = request.getfixturevalue("tour_viewer")
    widget.db = database
    widget.hand_ids = shown
    widget.annotation_column.load(shown)
    for hand_id in shown:
        tour._row(widget, hand_id)
    return widget


def test_the_tournament_viewer_creates_the_tag_typed_in_its_picker(qtbot, tournament) -> None:
    first, second = tournament.hand_ids
    tournament.view.selectRow(0)
    catalog = _open_picker(qtbot, tournament)

    qtbot.keyClicks(catalog.new_tag, "bubble spot")
    qtbot.keyClick(catalog.new_tag, Qt.Key.Key_Return)

    assert _tags(tournament, first) == ("bubble spot",)
    assert not _tags(tournament, second)
    assert "bubble spot" in tournament.annotation_column.words(first)
    assert not catalog.new_tag.text()


def test_the_tournament_menu_tags_its_hand_with_nothing_selected(qtbot, tournament) -> None:
    hand_id = tournament.hand_ids[1]
    tournament.view.clearSelection()
    tournament.show()
    qtbot.waitExposed(tournament)
    menu = QMenu()
    tournament._add_annotation_actions(menu, hand_id, QPoint(20, 20))

    menu.actions()[0].trigger()
    qtbot.waitUntil(lambda: tournament.row_tags.popup_open)
    catalog = tournament.row_tags.view()

    assert catalog.isEnabled(), "the list a menu opens must accept a click"
    _check(catalog, "Bluff")
    assert _tags(tournament, hand_id) == ("Bluff",)


def test_several_tags_fit_in_one_opening_of_the_tournament_list(qtbot, tournament, monkeypatch) -> None:
    hand_id = tournament.hand_ids[0]
    tournament.view.selectRow(0)
    loads: list[Any] = []
    monkeypatch.setattr(tournament, "loadHands", loads.append)
    tournament.review_filter.edit_state(FILTER_TO_REVIEW)
    tournament.review_filter.apply()
    catalog = _open_picker(qtbot, tournament)

    _check(catalog, "Bluff")
    _check(catalog, "Study")
    assert set(_tags(tournament, hand_id)) == {"Bluff", "Study"}
    assert not loads, "the reload waits for the list"

    tournament.row_tags.close_popup()
    qtbot.waitUntil(lambda: len(loads) == 1)
