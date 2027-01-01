"""The compact Annotations column of the cash Hand Viewer (#976).

The issue asks for four things here, and each has its own test: the metadata of a
page is read in a bounded number of statements (never per row, never while
painting), the row shows the favorite mark in exactly one visible column, a review
edit repaints the row it touched and nothing else, and a read that started before
an edit never overwrites the row with what it saw.
"""

# pylint: disable=protected-access  # the tests drive the page load and row selection directly

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.annotation_cell import annotations_words
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_annotation_metadata import HandAnnotations
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, HandBookmarkRepository
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.table_export import table_text
from tests.bookmark_db import user_tags

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

REPO = Path(__file__).resolve().parents[2]
CASH_FILE = REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt"


@pytest.fixture
def database(tmp_path: Path):
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-databaseName": str(tmp_path / "annotations.sqlite3"),
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    schema = Database(config)
    schema.recreate_tables()
    schema.close_connection()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.setCallHud(False)
    importer.addImportFile(str(CASH_FILE), "auto")
    importer.runImport()
    importer.close()
    db = Database(config)
    yield db
    db.close_connection()


@pytest.fixture
def viewer(database, monkeypatch):
    """A real viewer over a real database, building its rows the way it always does."""
    if QApplication.instance() is None:
        QApplication([])
    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    cursor = database.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    hand_ids = [int(row[0]) for row in cursor.fetchall()]

    conf = MagicMock()
    with patch("fpdb_3_legacy.Database.Database", return_value=database):
        widget = GuiHandViewer(conf, MagicMock(), None)
    widget.filters = MagicMock()
    widget.filters.getCards.return_value = {}
    widget.filters.getDates.return_value = ("2000-01-01 00:00:00", "2100-01-01 00:00:00")
    widget.filters.get_hero_for_site.side_effect = lambda _sitename, hand: hand.hero

    def _no_box(*args: Any, **_kw: Any) -> None:
        raise AssertionError(f"unexpected message box: {args[1:3]}")

    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.QMessageBox.warning", _no_box)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.gui_empty_state.show_no_data", lambda *_a, **_k: None)
    widget.hand_ids = hand_ids  # type: ignore[attr-defined]
    yield widget
    widget.deleteLater()


def _row_of(viewer: Any, hand_id: int) -> int:
    column = viewer.colnum["HandId"]
    for row in range(viewer.model.rowCount()):
        item = viewer.model.item(row, column)
        if item is not None and item.text() == str(hand_id):
            return row
    raise AssertionError(f"hand {hand_id} is not on the page")


def _cell(viewer: Any, hand_id: int, name: str):
    return viewer.model.item(_row_of(viewer, hand_id), viewer.colnum[name])


def _says(viewer: Any, hand_id: int) -> str:
    """What the Annotations cell announces: its accessible name."""
    return _cell(viewer, hand_id, "Annotations").data(Qt.ItemDataRole.AccessibleTextRole) or ""


def _flags_text(viewer: Any, hand_id: int) -> str:
    return _cell(viewer, hand_id, "Flags").text()


def _tag_id(viewer: Any, name: str) -> int:
    matches = [tag.id for tag in user_tags(HandBookmarkRepository(viewer.db)) if tag.name == name]
    assert len(matches) == 1, f"the catalogue does not hold exactly one {name!r}"
    return matches[0]


def test_the_annotations_column_is_visible_by_default_and_flags_stays_factual(viewer) -> None:
    """Review work is the default use of this viewer, and the star is in one column only (#976)."""
    first, second = viewer.hand_ids[0], viewer.hand_ids[1]
    HandBookmarkRepository(viewer.db).mark(second)

    assert viewer.reload_hands([first, second])

    assert "Annotations" in viewer.visible_columns
    assert not viewer.view.isColumnHidden(viewer.colnum["Annotations"])
    assert "★" not in _flags_text(viewer, second), "the Flags cell keeps the facts of the hand, not the annotation"
    assert _says(viewer, second).startswith("Favorite")
    assert _says(viewer, first) == "", "a hand with no bookmark has no annotation to show"


def test_the_star_moves_between_the_two_columns_and_never_shows_in_both(viewer) -> None:
    hand_id = viewer.hand_ids[0]
    HandBookmarkRepository(viewer.db).mark(hand_id)
    viewer.reload_hands([hand_id])

    viewer._set_column_visible("Annotations", False)

    assert viewer.view.isColumnHidden(viewer.colnum["Annotations"])
    assert _flags_text(viewer, hand_id).startswith("★"), "a layout saved before #976 still shows the star"
    assert not viewer.view.isColumnHidden(viewer.colnum["Flags"])

    viewer._set_column_visible("Annotations", True)

    assert not _flags_text(viewer, hand_id).startswith("★"), "the two visible columns never carry it at once"
    assert _says(viewer, hand_id).startswith("Favorite")


def test_a_page_costs_two_statements_whatever_it_holds(viewer, monkeypatch) -> None:
    """Bounded metadata, not a query per row: measured on the loads the viewer really does."""
    ids = viewer.hand_ids[:6]
    repo = HandBookmarkRepository(viewer.db)
    for hand_id in ids:
        repo.mark(hand_id)
    seen: list[str] = []
    real_run = HandBookmarkRepository._run

    def counting(self, statement: str, params: tuple = ()):
        seen.append(statement)
        return real_run(self, statement, params)

    monkeypatch.setattr(HandBookmarkRepository, "_run", counting)
    viewer.reload_hands(ids[:1])
    one_row = list(seen)
    seen.clear()
    viewer.reload_hands(ids)
    six_rows = list(seen)
    seen.clear()
    viewer.page_size = 2
    viewer.reload_hands(ids)
    first_page = list(seen)
    seen.clear()
    viewer.render_page(1)
    second_page = list(seen)
    monkeypatch.undo()

    assert one_row == ["bookmark_annotations_for_ids"]
    assert six_rows == one_row, f"the page cost {len(six_rows)} statements for six rows, {len(one_row)} for one"
    assert first_page == one_row and second_page == one_row, "a second page costs the same one statement"


def test_a_note_is_reported_as_present_or_absent_and_never_by_its_text(viewer) -> None:
    with_note, without_note = viewer.hand_ids[0], viewer.hand_ids[1]
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(with_note)
    repo.mark(without_note)
    repo.set_note(with_note, "hero call au turn, à revoir")
    repo.set_note(without_note, "")
    viewer.reload_hands([with_note, without_note])

    assert "Note" in _says(viewer, with_note) and "No note" not in _says(viewer, with_note)
    assert "No note" in _says(viewer, without_note) and "hero call" not in _says(viewer, without_note)
    assert "hero call" not in _says(viewer, with_note), "presence only, never the text"


def test_a_tag_rename_and_a_tag_deletion_repaint_the_page(viewer) -> None:
    hand_id = viewer.hand_ids[0]
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(hand_id)
    repo.create_tag("alice")
    repo.assign_tag(hand_id, "alice")
    viewer.reload_hands([hand_id])
    assert "alice" in _says(viewer, hand_id)

    repo.rename_tag("alice", "river bluff")
    viewer._reload_page_annotations()
    assert "river bluff" in _says(viewer, hand_id), "a rename invalidates the rows that name the tag"

    repo.delete_tag("river bluff")
    viewer._reload_page_annotations()
    assert "river bluff" not in _says(viewer, hand_id)
    assert _says(viewer, hand_id).startswith("Favorite"), "the favorite survives the tag"


def test_deleted_applied_tag_does_not_apply_the_current_draft(viewer) -> None:
    repo = HandBookmarkRepository(viewer.db)
    for name in ("first", "second", "draft"):
        repo.create_tag(name)
    ids = {tag.name: tag.id for tag in repo.list_tags()}
    viewer.review_filter.edit_tags([ids["first"], ids["second"]])
    viewer.review_filter.apply()
    viewer.review_filter.edit_tags([ids["draft"]])
    repo.delete_tag("second")

    assert viewer._reload_after_tag_change()
    assert viewer.review_filter.applied.tag_ids == (ids["first"],)
    assert viewer.review_filter.draft.tag_ids == (ids["draft"],)
    assert viewer.review_filter.pending


def test_a_read_that_started_before_an_edit_never_overwrites_the_row(viewer, monkeypatch) -> None:
    """The stale-generation rule: a response generated before the edit is dropped (#917, #976)."""
    hand_id = viewer.hand_ids[0]
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(hand_id)
    repo.create_tag("alice")
    repo.assign_tag(hand_id, "alice")
    viewer.reload_hands([hand_id])
    viewer.view.selectRow(0)
    stale = HandAnnotations(hand_id=hand_id, tags=(), has_note=True, review_status=REVIEW_REVIEWED)

    def read_started_before_the_edit(self, hand_ids):  # pylint: disable=unused-argument
        # An edit lands while this read is in flight: what it is about to return
        # describes the state before that edit.
        viewer.annotation_column.generation.bump()
        return {int(hand_id): stale}

    repo.mark(hand_id)
    viewer.set_hand_review(hand_id, REVIEW_REVIEWED)
    monkeypatch.setattr(HandBookmarkRepository, "annotations_for_hand_ids", read_started_before_the_edit)

    viewer.refresh_annotations([hand_id])
    monkeypatch.undo()

    says = _says(viewer, hand_id)
    assert "alice" in says, "the tag the edit left in place is still shown"
    assert "No note" in says, "the stale response claimed a note: it was never applied"


def test_a_saved_note_and_review_state_repaint_that_row_only(viewer, monkeypatch) -> None:
    first, second = viewer.hand_ids[0], viewer.hand_ids[1]
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    repo.mark(second)
    viewer.reload_hands([first, second])
    before_other = _says(viewer, second)
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_annotation_actions.QInputDialog.getMultiLineText",
        lambda *_a, **_k: ("the river is thin", True),
    )

    assert viewer.edit_hand_note(first)
    assert viewer.set_hand_review(first, REVIEW_REVIEWED)

    says = _says(viewer, first)
    assert "Note" in says and "No note" not in says
    assert "Reviewed" in says
    assert "the river is thin" not in says, "the note presence is shown, never its text"
    assert _says(viewer, second) == before_other


def test_tagging_an_unmarked_hand_favorites_it_visibly(viewer) -> None:
    """A stored hand that was never bookmarked can be tagged, and the star says so at once."""
    hand_id = viewer.hand_ids[0]
    repo = HandBookmarkRepository(viewer.db)
    repo.create_tag("alice")
    viewer.reload_hands([hand_id])
    viewer.view.selectRow(0)
    assert _says(viewer, hand_id) == ""

    viewer._assign_tag_to_targets(_tag_id(viewer, "alice"), True)

    assert repo.is_marked(hand_id)
    says = _says(viewer, hand_id)
    assert says.startswith("Favorite") and "alice" in says
    assert viewer.row_tags.isEnabled()

    viewer._assign_tag_to_targets(_tag_id(viewer, "alice"), False)

    assert repo.is_marked(hand_id), "removing the last tag does not remove the favorite"
    assert "alice" not in _says(viewer, hand_id)


def test_an_explicit_multi_row_selection_is_tagged_in_one_action(viewer) -> None:
    ids = viewer.hand_ids[:3]
    repo = HandBookmarkRepository(viewer.db)
    repo.create_tag("alice")
    viewer.reload_hands(ids)
    selection = viewer.view.selectionModel()
    for row in range(3):
        flag = QItemSelectionModel.SelectionFlag.Select
        selection.select(viewer.filterModel.index(row, 0), flag)
    assert sorted(viewer.selected_hand_ids()) == sorted(ids)

    viewer._assign_tag_to_targets(_tag_id(viewer, "alice"), True)

    assert all(repo.is_marked(hand_id) for hand_id in ids)
    assert all("alice" in _says(viewer, hand_id) for hand_id in ids)


def test_a_selected_hand_with_no_bookmark_shares_no_tag_with_the_others(viewer) -> None:
    """A hand with no bookmark carries no tag, so a selection of it and a tagged hand shares none.

    Dropping such a hand from the intersection instead reports the other hand's tags as
    set on both, and the next toggle removes them from the one that has them (#976).
    """
    tagged, plain = viewer.hand_ids[0], viewer.hand_ids[1]
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(tagged)
    repo.create_tag("alice")
    repo.assign_tag(tagged, "alice")
    viewer.reload_hands([tagged, plain])
    assert viewer.annotation_column.of(plain) is None, "the second hand holds no bookmark at all"

    selection = viewer.view.selectionModel()
    for row in (0, 1):
        selection.select(viewer.filterModel.index(row, 0), QItemSelectionModel.SelectionFlag.Select)
    assert sorted(viewer.selected_hand_ids()) == sorted([tagged, plain])

    # The picker reads the catalogue when it opens, and marks what both hands carry.
    viewer._refresh_row_tags()
    assert viewer.row_tags.assigned() == (), "the tagged hand's tag is not shared with the other"

    # Tagging both makes the tag shared, and the control says so at once.
    viewer._assign_tag_to_targets(_tag_id(viewer, "alice"), True)
    assert repo.is_marked(plain)
    viewer._refresh_row_tags()
    assert viewer.row_tags.assigned() == (_tag_id(viewer, "alice"),), "now every target carries it"


def test_a_doubled_device_ratio_draws_the_same_cell_not_a_bigger_one(qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
    """A HiDPI pixmap maps logical pixels itself; scaling the painter again clips the cell (#976)."""
    from fpdb_3_legacy.annotation_cell import CELL_HEIGHT, annotations_pixmap
    from fpdb_3_legacy.hand_annotation_model import HandTag

    tags = tuple(HandTag(id=index, name=f"tag {index}", color=None, description=None) for index in range(1, 4))
    annotated = HandAnnotations(hand_id=1, tags=tags, has_note=True, review_status=REVIEW_REVIEWED)
    one = annotations_pixmap(annotated, ratio=1.0)
    two = annotations_pixmap(annotated, ratio=2.0)

    assert two.devicePixelRatio() == 2.0
    assert two.width() / two.devicePixelRatio() == one.width(), "the logical canvas does not grow"
    one_box = _ink_box(one)
    two_box = _ink_box(two)
    # Measured in logical pixels: half a device pixel is the resolution at this ratio.
    assert abs(two_box[0] - one_box[0]) <= 0.75, "the cell starts where it does at ratio 1"
    assert abs(two_box[3] - one_box[3]) <= 0.75, "the cell is as tall as it is at ratio 1"
    assert two_box[3] < CELL_HEIGHT, "the marks are drawn inside the cell, not clipped by it"


def _ink_box(pixmap) -> tuple[float, float, float, float]:
    """The ink of a pixmap in logical pixels: left, top, right and bottom edges."""
    image = pixmap.toImage()
    ratio = pixmap.devicePixelRatio()
    left, top, right, bottom = float(image.width()), float(image.height()), 0.0, 0.0
    for y in range(image.height()):
        for x in range(image.width()):
            if image.pixelColor(x, y).alpha():
                left, top = min(left, x / ratio), min(top, y / ratio)
                right, bottom = max(right, (x + 1) / ratio), max(bottom, (y + 1) / ratio)
    return left, top, right, bottom


def test_the_annotation_words_name_every_tag_including_the_folded_ones(viewer) -> None:
    hand_id = viewer.hand_ids[0]
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(hand_id)
    for name in ("alice", "bob", "carol", "dave", "erin"):
        repo.create_tag(name)
        repo.assign_tag(hand_id, name)
    viewer.reload_hands([hand_id])

    says = _says(viewer, hand_id)

    assert "+2 more" in says, "the cell folds what it has no room for and counts it"
    assert "erin" in says and "dave" in says, "the folded tags are still named, never dropped"
    annotations = viewer.annotation_column.of(hand_id)
    assert annotations_words(annotations) == says


def test_the_cell_draws_the_marks_it_holds_and_stays_one_row_high(qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
    """A drawn cell is still a shape, not a label: the star is drawn and the icons bounded."""
    from fpdb_3_legacy.annotation_cell import CELL_HEIGHT, annotations_pixmap
    from fpdb_3_legacy.hand_annotation_model import HandTag

    tags = tuple(HandTag(id=index, name=f"tag {index}", color=None, description=None) for index in range(1, 6))
    five = HandAnnotations(hand_id=1, tags=tags, has_note=True, review_status=REVIEW_REVIEWED)
    pixmap = annotations_pixmap(five)
    image = pixmap.toImage()

    assert not pixmap.isNull() and pixmap.width() > annotations_pixmap(HandAnnotations(hand_id=2)).width()
    assert round(pixmap.height() / pixmap.devicePixelRatio()) == CELL_HEIGHT, "one row high, whatever it holds"
    assert any(image.pixelColor(x, y).alpha() for x in range(image.width() // 2) for y in range(image.height())), (
        "the star is drawn, not left transparent"
    )
    assert annotations_pixmap(five, limit=len(tags)).width() > pixmap.width(), "the icons really are folded"
    assert annotations_pixmap(None).width() <= 2, "a hand with no bookmark draws nothing"


def test_the_export_never_carries_a_tag_name_or_a_note(viewer) -> None:
    """The default export of the table says the favorite mark and nothing private (#976)."""
    hand_id = viewer.hand_ids[0]
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(hand_id)
    repo.create_tag("alice")
    repo.assign_tag(hand_id, "alice")
    repo.set_note(hand_id, "the river is thin")
    viewer.reload_hands([hand_id])

    exported = table_text(viewer.view, whole_table=True, include_headers=True, delimiter="\t")

    assert "alice" not in exported, "a tag name is not part of a default export"
    assert "the river is thin" not in exported, "a private note never leaves through an export"
    assert "★" in exported, "the favorite mark the Flags column always exported is still there"
