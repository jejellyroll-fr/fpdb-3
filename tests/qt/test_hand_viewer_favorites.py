"""Favorite hands in the Hand Viewer: the star in Flags and the context-menu toggle (#973)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QIcon, QPixmap, QStandardItem
from PySide6.QtWidgets import QApplication, QMenu, QSizePolicy, QWidget

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.hand_review_filter import FILTER_ALL, FILTER_FAVORITES, FILTER_REVIEWED, FILTER_TO_REVIEW
from fpdb_3_legacy.hand_viewer_selection import (
    HandViewerSelectionDelegate,
    _relative_luminance,
    apply_hand_viewer_selection_style,
)
from fpdb_3_legacy.Importer import Importer
from tests.bookmark_db import user_tags
from tests.helpers.qt_application_state import application_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

REPO = Path(__file__).resolve().parents[2]
CASH_FILE = REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt"


class _RecordingMenu(QMenu):
    opened: list[list[str]] = []
    choose: str | None = None

    def exec(self, *args: Any) -> None:  # type: ignore[override]
        _RecordingMenu.opened.append([a.text() for a in self.actions() if not a.isSeparator()])
        for action in self.actions():
            if action.text() == _RecordingMenu.choose:
                action.trigger()


@pytest.fixture
def database(tmp_path: Path):
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    params = config.get_db_parameters()
    params.update(
        {"db-server": "sqlite", "db-backend": 4, "db-databaseName": str(tmp_path / "fav.sqlite3"), "db-path": ""}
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
    if QApplication.instance() is None:
        QApplication([])
    from fpdb_3_legacy.GuiHandViewer import GuiHandViewer

    cursor = database.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    hand_ids = [int(r[0]) for r in cursor.fetchall()][:2]

    conf = MagicMock()
    with patch("fpdb_3_legacy.Database.Database", return_value=database):
        widget = GuiHandViewer(conf, MagicMock(), None)
    widget.filters = MagicMock()
    widget.filters.getCards.return_value = {}
    widget.filters.getDates.return_value = ("2000-01-01 00:00:00", "2100-01-01 00:00:00")
    widget.filters.replace_placeholders_with_filter_values = lambda q: (
        q.replace("<game_test>", "")
        .replace("<limit_test>", "")
        .replace("<player_test>", "")
        .replace("<position_test>", "")
    )

    # A modal box would hang the run: fail loudly instead.
    def _no_box(*args: Any, **_kw: Any) -> None:
        raise AssertionError(f"unexpected message box: {args[1:3]}")

    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.QMessageBox.warning", _no_box)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.gui_empty_state.show_no_data", lambda *_a, **_k: None)
    widget.importhand = lambda hand_id: MagicMock(name=f"hand {hand_id}")
    widget._hand_flags = lambda _hand: "AI SD"

    def add_row(hand_id, _hand) -> None:
        row = [QStandardItem("") for _ in range(len(widget.colnum))]
        row[widget.colnum["HandId"]] = QStandardItem(str(hand_id))
        row[widget.colnum["Flags"]] = QStandardItem(widget._flags_with_bookmark(hand_id, widget._hand_flags(None)))
        widget.model.appendRow(row)

    monkeypatch.setattr(widget, "addHandRow", add_row)
    # The star moves to the Annotations column when it is on screen (#976); this file
    # pins the mark the Flags cell keeps, which is what a layout saved before #976 has.
    widget.visible_columns.discard("Annotations")
    widget.hand_ids = hand_ids  # type: ignore[attr-defined]
    yield widget
    widget.deleteLater()


def _flags(widget: Any) -> list[str]:
    col = widget.colnum["Flags"]
    return [widget.model.item(r, col).text() for r in range(widget.model.rowCount())]


@pytest.mark.parametrize(
    ("theme", "selection_background"),
    [("dark_teal.xml", "#6effe8"), ("light_blue.xml", "#75a7ff")],
)
def test_selected_rows_meet_contrast_in_both_themes(viewer, qtbot, theme, selection_background) -> None:
    background = QColor(selection_background)
    assert viewer.reload_hands(viewer.hand_ids)
    view = viewer.view
    view.setItemDelegate(HandViewerSelectionDelegate(view, background))
    apply_hand_viewer_selection_style(view, background)
    proxy_index = view.model().index(0, viewer.colnum["Flags"])
    source_row = view.model().mapToSource(proxy_index).row()
    for column in range(viewer.model.columnCount()):
        item = viewer.model.item(source_row, column)
        if item is not None:
            item.setBackground(QColor("#6effe8"))
            item.setForeground(QColor("#00ff00"))
    qtbot.addWidget(viewer)
    viewer.resize(1400, 820)
    viewer.show()
    QApplication.processEvents()
    view.horizontalScrollBar().setValue(0)
    view.selectRow(0)
    qtbot.wait(30)

    row_rect = view.visualRect(proxy_index)
    image = view.viewport().grab().toImage()
    scale = image.devicePixelRatio()
    left = round(row_rect.left() * scale)
    right = round(row_rect.right() * scale)
    top = round(row_rect.top() * scale)
    bottom = round(row_rect.bottom() * scale)
    rendered_background = image.pixelColor(right - round(8 * scale), (top + bottom) // 2)
    text_left = left + round(10 * scale)
    text_right = min(right - round(8 * scale), left + round(90 * scale))
    middle = (top + bottom) // 2
    dark_text_pixels = light_text_pixels = 0
    for y in range(middle - round(7 * scale), middle + round(7 * scale)):
        for x in range(text_left, text_right):
            pixel = image.pixelColor(x, y)
            if pixel.red() < 100 and pixel.green() < 100 and pixel.blue() < 100:
                dark_text_pixels += 1
            if pixel.red() > 235 and pixel.green() > 235 and pixel.blue() > 235:
                light_text_pixels += 1
    assert dark_text_pixels or light_text_pixels, "selected text was not visible in its cell"
    foreground = QColor("#000000" if dark_text_pixels > light_text_pixels else "#ffffff")
    light = max(_relative_luminance(rendered_background), _relative_luminance(foreground))
    dark = min(_relative_luminance(rendered_background), _relative_luminance(foreground))
    ratio = (light + 0.05) / (dark + 0.05)
    assert ratio >= 4.5, (
        f"{theme} selected text contrast is {ratio:.2f}:1 (background={rendered_background.name()}, "
        f"dark pixels={dark_text_pixels}, light pixels={light_text_pixels}, cell={row_rect}, dpr={scale})"
    )


def test_selected_row_keeps_image_only_card_decorations(viewer, qtbot) -> None:
    qtbot.addWidget(viewer)
    assert viewer.reload_hands([viewer.hand_ids[0]])
    cell = viewer.model.index(0, viewer.colnum["Street0"])
    card = QPixmap(18, 18)
    card.fill(QColor("#d02020"))
    viewer.model.setData(cell, QIcon(card), Qt.ItemDataRole.DecorationRole)
    viewer.view.setColumnHidden(viewer.colnum["Street0"], False)
    viewer.view.setColumnWidth(viewer.colnum["Street0"], 48)
    viewer.resize(1400, 820)
    viewer.show()
    QApplication.processEvents()
    proxy_cell = viewer.view.model().mapFromSource(cell)
    viewer.view.scrollTo(proxy_cell, viewer.view.ScrollHint.PositionAtCenter)
    viewer.view.selectRow(proxy_cell.row())
    qtbot.wait(30)

    rendered = viewer.view.viewport().grab().toImage()
    cell_rect = viewer.view.visualRect(proxy_cell)
    scale = rendered.devicePixelRatio()
    visible_decoration = any(
        (pixel := rendered.pixelColor(x, y)).red() > 160 and pixel.green() < 80 and pixel.blue() < 80
        for x in range(round(cell_rect.left() * scale), round((cell_rect.right() + 1) * scale))
        for y in range(round(cell_rect.top() * scale), round((cell_rect.bottom() + 1) * scale))
    )

    assert visible_decoration, "the selected row hid its image-only card decoration"


def test_favorites_show_a_star_in_flags_when_the_page_loads(viewer) -> None:
    first, second = viewer.hand_ids
    HandBookmarkRepository(viewer.db).mark(second)

    assert viewer.reload_hands([first, second])

    assert _flags(viewer) == ["AI SD", "★ AI SD"]


def test_toggling_a_favorite_persists_and_updates_the_row(viewer) -> None:
    first, second = viewer.hand_ids
    viewer.reload_hands([first, second])
    repo = HandBookmarkRepository(viewer.db)

    assert viewer.toggle_favorite(first) is True
    assert repo.is_marked(first)
    assert _flags(viewer) == ["★ AI SD", "AI SD"]

    assert viewer.toggle_favorite(first) is False
    assert not repo.is_marked(first)
    assert _flags(viewer) == ["AI SD", "AI SD"]


def test_the_context_menu_offers_the_matching_action(viewer, monkeypatch) -> None:
    first, _second = viewer.hand_ids
    viewer.reload_hands([first])
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.QMenu", _RecordingMenu)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.add_share_actions", lambda *_a, **_k: None)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.add_review_action", lambda *_a, **_k: None)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.add_batch_review_action", lambda *_a, **_k: None)
    viewer.hands[first] = MagicMock()

    def right_click() -> list[str]:
        _RecordingMenu.opened = []
        viewer.view.selectRow(0)
        local = viewer.view.visualRect(viewer.view.model().index(0, 0)).center()
        QApplication.sendEvent(
            viewer.view.viewport(), QContextMenuEvent(QContextMenuEvent.Reason.Mouse, local, QPoint(5, 5))
        )
        return _RecordingMenu.opened[0]

    _RecordingMenu.choose = "Add to favorites"
    assert "Add to favorites" in right_click()
    _RecordingMenu.choose = None
    assert HandBookmarkRepository(viewer.db).is_marked(first)
    assert "Remove from favorites" in right_click()


def test_a_database_failure_leaves_the_viewer_usable(viewer, monkeypatch) -> None:
    first, _second = viewer.hand_ids
    viewer.reload_hands([first])
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiHandViewer.HandBookmarkRepository.mark", lambda *_a: (_ for _ in ()).throw(OSError("x"))
    )
    warned: list[Any] = []
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.QMessageBox.warning", lambda *a: warned.append(a))

    assert viewer.toggle_favorite(first) is None
    assert warned
    assert _flags(viewer) == ["AI SD"]


def _query_ids(widget: Any) -> list[int]:
    return sorted(int(i) for i in widget.get_hand_ids_from_date_range(*widget.filters.getDates()))


def _choose_state(viewer, state: str) -> None:
    """Choose one of the four review states, as a person clicking the bar does."""
    viewer.review_bar.buttons[state].click()


def _close_filter_list(viewer) -> None:
    """Close the tag list, which is what applies what was ticked in it (#951)."""
    viewer.flag_tags.show_popup()
    viewer.flag_tags.close_popup()


def test_the_favorites_selector_narrows_the_query_before_paging(viewer) -> None:
    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    all_ids = _query_ids(viewer)
    repo.mark(second)

    _choose_state(viewer, FILTER_FAVORITES)
    assert _query_ids(viewer) == [second]
    _choose_state(viewer, FILTER_TO_REVIEW)
    assert _query_ids(viewer) == [second]
    _choose_state(viewer, FILTER_REVIEWED)
    assert _query_ids(viewer) == []
    _choose_state(viewer, FILTER_ALL)
    assert _query_ids(viewer) == all_ids
    assert first in all_ids


def _tick(viewer, name: str, checked: bool) -> None:
    """Tick one tag in the picker's own list, as a person does."""
    model = viewer.flag_tags.view().model
    for row in range(model.rowCount()):
        item = model.item(row)
        if item is not None and item.text() == name:
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            return
    raise AssertionError(f"the catalogue does not list {name!r}")


def test_the_tag_filter_filters_with_any_or_all_from_the_shared_picker(viewer) -> None:
    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    repo.mark(second)
    repo.create_tag("alice")
    repo.create_tag("bob")
    repo.assign_tag(first, "alice")
    repo.assign_tag(second, "alice")
    repo.assign_tag(second, "bob")
    viewer._refresh_tag_filter()
    assert viewer.flag_tags.text() == "Tags: None"
    everything = _query_ids(viewer)

    _tick(viewer, "alice", True)
    _tick(viewer, "bob", True)
    assert _query_ids(viewer) == everything, "two ticks are a draft: the population is not read yet"
    assert viewer.review_filter.pending
    _close_filter_list(viewer)
    assert _query_ids(viewer) == sorted([first, second])
    # This viewer is never shown, so no layout pass widens the closed control: it is
    # given room here and its summary drawn again at that width. The floor that keeps
    # a control readable is measured in tests/qt/test_tag_widgets.py (#976).
    viewer.flag_tags.resize(400, viewer.flag_tags.height())
    viewer.flag_tags.set_assigned(viewer.flag_tags.assigned())
    assert viewer.flag_tags.text() == "Tags: 2 selected"
    assert viewer.flag_tags.accessibleName() == "Tag filter: 2 selected"

    viewer._set_tag_mode("all")
    _close_filter_list(viewer)
    assert _query_ids(viewer) == [second]

    viewer._clear_tag_filter()
    assert _query_ids(viewer) == everything, "clearing the filter shows every hand again"
    assert viewer.flag_tags.text() == "Tags: None"
    assert not viewer.review_filter.applied.tag_ids


def test_a_tick_in_the_tag_list_is_a_draft_and_reads_the_population_once(viewer, monkeypatch) -> None:
    """Editing a draft must not fire a reload for every tick (#951, #976)."""
    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    for hand_id in (first, second):
        repo.mark(hand_id)
    for name in ("alice", "bob", "carol"):
        repo.create_tag(name)
    repo.assign_tag(first, "alice")
    repo.assign_tag(first, "bob")
    repo.assign_tag(second, "carol")
    viewer.review_filter.edit_tags(())
    viewer._refresh_tag_filter()  # pylint: disable=protected-access
    reloads: list[int] = []
    real_load = viewer.loadHands
    monkeypatch.setattr(viewer, "loadHands", lambda state: (reloads.append(1), real_load(state)))

    _tick(viewer, "alice", True)
    _tick(viewer, "bob", True)
    _tick(viewer, "carol", True)

    assert not reloads, f"three ticks read the population {len(reloads)} times"
    assert viewer.review_filter.pending, "the ticks are the draft the summary describes"
    assert viewer.review_filter.applied.tag_ids == (), "nothing was applied by ticking"

    viewer.flag_tags.show_popup()
    viewer.flag_tags.close_popup()

    assert len(reloads) == 1, f"closing the list read the population {len(reloads)} times"
    assert viewer.review_filter.applied.tag_ids == tuple(sorted(viewer.review_filter.draft.tag_ids))


def test_choosing_a_review_state_reads_the_population_once(viewer, monkeypatch) -> None:
    """A state is one choice, not a list of ticks: it applies and reads at once."""
    reloads: list[int] = []
    real_load = viewer.loadHands
    monkeypatch.setattr(viewer, "loadHands", lambda state: (reloads.append(1), real_load(state)))

    _choose_state(viewer, FILTER_TO_REVIEW)

    assert len(reloads) == 1
    assert viewer.review_filter.applied.state == FILTER_TO_REVIEW


def test_the_tag_filter_shows_the_icon_and_the_group_of_every_tag(viewer) -> None:
    repo = HandBookmarkRepository(viewer.db)
    repo.create_tag("alice")
    viewer._refresh_tag_filter()

    model = viewer.flag_tags.view().model
    rows = [model.item(row) for row in range(model.rowCount()) if model.item(row) is not None]
    tag_rows = [row for row in rows if row.text() not in {"Default tags", "Your tags"}]
    assert tag_rows and all(not row.icon().isNull() for row in tag_rows)
    assert {row.data(Qt.ItemDataRole.AccessibleTextRole) for row in tag_rows if row.text() == "alice"} == {"alice, Tag"}


def test_note_and_review_status_are_saved_from_the_viewer(viewer, monkeypatch) -> None:
    first, _second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_annotation_actions.QInputDialog.getMultiLineText",
        lambda *_a, **_k: ("check the river", True),
    )

    assert viewer.edit_hand_note(first)
    assert viewer.set_hand_review(first, "reviewed")

    bookmark = repo.get(first)
    assert (bookmark.note, bookmark.review_status) == ("check the river", "reviewed")
    assert repo.is_marked(first), "reviewing must not remove the favorite"


def test_a_failed_save_is_reported_and_shows_no_success(viewer, monkeypatch) -> None:
    first, _second = viewer.hand_ids
    warnings: list[str] = []
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.QMessageBox.warning", lambda *a, **_k: warnings.append(a[1]))

    assert viewer.set_hand_review(first, "reviewed") is False, "an unmarked hand cannot be reviewed"
    assert warnings == ["Favorite hands"]


def test_annotation_actions_are_offered_for_favorites_only(viewer, monkeypatch) -> None:
    first, _second = viewer.hand_ids
    viewer.reload_hands([first])
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.QMenu", _RecordingMenu)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.add_share_actions", lambda *_a, **_k: None)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.add_review_action", lambda *_a, **_k: None)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.add_batch_review_action", lambda *_a, **_k: None)
    viewer.hands[first] = MagicMock()

    def open_menu() -> list[str]:
        _RecordingMenu.opened = []
        viewer.view.selectRow(0)
        local = viewer.view.visualRect(viewer.view.model().index(0, 0)).center()
        QApplication.sendEvent(
            viewer.view.viewport(), QContextMenuEvent(QContextMenuEvent.Reason.Mouse, local, QPoint(5, 5))
        )
        return _RecordingMenu.opened[0]

    # Tagging is offered for every stored hand -- tagging also favorites it -- while
    # the note and the review state need a bookmark that already exists (#976).
    assert "Edit tags…" in open_menu()
    entries = open_menu()
    assert "Edit note…" not in entries and "Mark as reviewed" not in entries
    viewer.toggle_favorite(first)
    entries = open_menu()
    assert {"Edit tags…", "Edit note…", "Mark as reviewed"} <= set(entries)
    viewer.set_hand_review(first, "reviewed")
    assert "Mark as to review" in open_menu()


def _tick_catalog(dialog, name: str, checked: bool) -> None:
    """Tick one tag in the dialog's own catalogue list."""
    model = dialog.view.model
    for row in range(model.rowCount()):
        item = model.item(row)
        if item is not None and item.text() == name:
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            return
    raise AssertionError(f"the catalogue does not list {name!r}")


def test_the_tag_dialogs_assign_create_rename_and_delete(viewer, monkeypatch) -> None:
    from PySide6.QtWidgets import QDialog, QMessageBox

    from fpdb_3_legacy.hand_bookmark_dialogs import HandTagsDialog, TagManagerDialog

    first, _second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    repo.create_tag("alice")

    dialog = HandTagsDialog(repo, first)
    _tick_catalog(dialog, "alice", True)
    assert repo.get(first).tags == ("alice",), "a toggle is saved as it is made"
    assert dialog.changed()
    dialog.view.new_tag.setText("bob")
    dialog.view.add_button.click()
    assert sorted(repo.get(first).tags) == ["alice", "bob"]
    assert dialog.chips.chip_labels() == ["alice", "bob"]
    dialog.close_dialog()
    assert dialog.result() == QDialog.DialogCode.Accepted

    again = HandTagsDialog(repo, first)
    assert set(again.tags()) == {tag.id for tag in repo.tags_for_hand_ids([first])[first]}
    _tick_catalog(again, "alice", False)
    assert repo.get(first).tags == ("bob",)
    again.close_dialog()
    assert again.result() == QDialog.DialogCode.Accepted

    untouched = HandTagsDialog(repo, first)
    untouched.close_dialog()
    assert untouched.result() == QDialog.DialogCode.Rejected, "a dialog that changed nothing says so"
    assert not untouched.changed()

    # The title bar's X reaches QDialog.reject(), not close_dialog(): a toggle saved
    # before it must still be reported, or the caller keeps a hand it no longer matches.
    dismissed = HandTagsDialog(repo, first)
    _tick_catalog(dismissed, "bob", False)
    dismissed.show()
    dismissed.close()  # the title bar's X: Qt turns it into reject(), not into done(0)
    assert dismissed.result() == QDialog.DialogCode.Accepted
    assert not repo.get(first).tags, "the toggle was saved before the window was dismissed"

    manager = TagManagerDialog(repo)
    manager.tag_list.setCurrentRow(0)
    monkeypatch.setattr("fpdb_3_legacy.hand_bookmark_dialogs.QInputDialog.getText", lambda *_a, **_k: ("carol", True))
    manager.rename_tag()
    assert [tag.name for tag in user_tags(repo)] == ["bob", "carol"]
    manager.tag_list.setCurrentRow(0)
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_bookmark_dialogs.QMessageBox.question", lambda *_a, **_k: QMessageBox.StandardButton.No
    )
    manager.delete_tag()
    assert len(user_tags(repo)) == 2, "declining the confirmation keeps the tag"
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_bookmark_dialogs.QMessageBox.question", lambda *_a, **_k: QMessageBox.StandardButton.Yes
    )
    manager.delete_tag()
    assert [tag.name for tag in user_tags(repo)] == ["carol"]
    assert not repo.get(first).tags
    assert repo.is_marked(first)


def test_removing_a_filtered_tag_and_closing_with_the_x_refreshes_the_population(viewer, monkeypatch) -> None:
    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    repo.mark(second)
    repo.create_tag("alice")
    repo.assign_tag(first, "alice")
    viewer._refresh_tag_filter()  # pylint: disable=protected-access
    _tick(viewer, "alice", True)
    _close_filter_list(viewer)
    assert _query_ids(viewer) == [first]

    from fpdb_3_legacy.hand_bookmark_dialogs import HandTagsDialog

    def close_with_x(dialog):
        _tick_catalog(dialog, "alice", False)  # the toggle is saved as it is made
        dialog.show()
        dialog.close()  # the title bar's X
        return int(dialog.result())

    monkeypatch.setattr(HandTagsDialog, "exec", close_with_x)

    assert viewer.edit_hand_tags(first) is True, "the X reports what was saved, as Accept does"
    assert _query_ids(viewer) == [], "a hand that no longer matches the filter leaves the population"


def _row_ids(widget: Any) -> list[int]:
    col = widget.colnum["HandId"]
    return [int(widget.model.item(r, col).text()) for r in range(widget.model.rowCount())]


def test_a_change_that_leaves_the_filter_removes_the_hand_from_the_population(viewer) -> None:
    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    repo.mark(second)
    _choose_state(viewer, FILTER_TO_REVIEW)
    assert sorted(viewer.all_handids) == sorted([first, second])

    assert viewer.set_hand_review(first, "reviewed")
    assert viewer.all_handids == [second]
    assert _row_ids(viewer) == [second]

    assert viewer.toggle_favorite(second) is False
    assert viewer.all_handids == []


def test_a_note_edit_does_not_reload_the_hands(viewer, monkeypatch) -> None:
    first, _second = viewer.hand_ids
    HandBookmarkRepository(viewer.db).mark(first)
    _choose_state(viewer, FILTER_FAVORITES)
    reloads: list[int] = []
    monkeypatch.setattr(viewer, "loadHands", lambda *_a: reloads.append(1))
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_annotation_actions.QInputDialog.getMultiLineText", lambda *_a, **_k: ("seen", True)
    )

    assert viewer.edit_hand_note(first)
    assert not reloads


def test_a_selection_sent_by_another_tab_is_not_replaced_by_the_viewer_query(viewer) -> None:
    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    _choose_state(viewer, FILTER_TO_REVIEW)
    assert viewer.reload_hands([second], heroes={second: "alice"})

    assert viewer.set_hand_review(first, "reviewed")

    assert viewer.all_handids == [second]
    assert viewer.sent_heroes == {second: "alice"}


def test_the_tags_of_a_hand_are_saved_all_or_nothing(viewer, monkeypatch) -> None:
    from fpdb_3_legacy.hand_bookmarks import BookmarkError

    first, _second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    repo.set_tags(first, {"alice", "bob"})
    assert repo.get(first).tags == ("alice", "bob")

    repo.set_tags(first, {"bob", "carol"})
    assert repo.get(first).tags == ("bob", "carol")

    with pytest.raises(BookmarkError):
        repo.set_tags(first, {"dave", "x" * 200})
    assert repo.get(first).tags == ("bob", "carol")
    assert "dave" not in {tag.name for tag in repo.list_tags()}

    original = repo._run

    def fail_on_second_link(name, params=()):
        if name == "tag_link_insert" and fail_on_second_link.calls:
            raise RuntimeError("disk full")
        fail_on_second_link.calls += name == "tag_link_insert"
        return original(name, params)

    fail_on_second_link.calls = 0
    monkeypatch.setattr(repo, "_run", fail_on_second_link)
    with pytest.raises(RuntimeError):
        repo.set_tags(first, {"bob", "carol", "erin", "frank"})
    monkeypatch.undo()
    assert HandBookmarkRepository(viewer.db).get(first).tags == ("bob", "carol")


def test_deleting_a_filtered_tag_keeps_a_selection_sent_by_another_tab(viewer, monkeypatch) -> None:
    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    tag = repo.create_tag("alice")
    viewer.review_filter.edit_tags([tag.id])
    viewer.review_filter.apply()
    assert viewer.reload_hands([second], heroes={second: "alice"})

    def delete_the_tag(*_args: Any) -> int:
        repo.delete_tag("alice")
        return 0

    monkeypatch.setattr("fpdb_3_legacy.hand_annotation_actions.TagManagerDialog.exec", delete_the_tag)
    viewer.manage_tags()

    assert not viewer.review_filter.applied.tag_ids
    assert viewer.all_handids == [second]
    assert viewer.sent_heroes == {second: "alice"}


def test_deleting_the_last_filtered_tag_reloads_the_viewer_population(viewer, monkeypatch) -> None:
    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    tag = repo.create_tag("alice")
    repo.assign_tag(first, "alice")
    viewer.review_filter.edit_tags([tag.id])
    viewer.review_filter.apply()
    viewer.loadHands(None)
    assert viewer.all_handids == [first]

    def delete_the_tag(*_args: Any) -> int:
        repo.delete_tag("alice")
        return 0

    monkeypatch.setattr("fpdb_3_legacy.hand_annotation_actions.TagManagerDialog.exec", delete_the_tag)
    viewer.manage_tags()

    assert not viewer.review_filter.applied.tag_ids
    assert set(viewer.all_handids) >= {first, second}


def test_a_favorite_set_from_the_replayer_updates_the_viewer(viewer) -> None:
    first, second = viewer.hand_ids
    viewer.reload_hands([first, second])
    HandBookmarkRepository(viewer.db).mark(first)  # what the replayer's review pane does

    viewer._on_annotations_changed(first)

    assert _flags(viewer) == ["★ AI SD", "AI SD"]
    assert first in viewer._bookmarked
    HandBookmarkRepository(viewer.db).unmark(first)
    viewer._on_annotations_changed(first)
    assert _flags(viewer) == ["AI SD", "AI SD"]


def test_removing_an_annotated_favorite_names_what_it_deletes_and_keeps_it_on_no(viewer, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    repo.set_note(first, "relance au turn — « hero call », second pair")
    repo.assign_tag(first, "bluff")
    repo.set_review_status(first, "reviewed")
    viewer.reload_hands([first, second])
    site_hand_no = repo.get(first).site_hand_no  # type: ignore[union-attr]
    asked: list[str] = []

    def decline(_parent: Any, _title: str, text: str, *_args: Any, **_kwargs: Any) -> QMessageBox.StandardButton:
        asked.append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr("fpdb_3_legacy.hand_bookmark_dialogs.QMessageBox.question", decline)

    assert viewer.toggle_favorite(first) is True

    assert asked, "removing a favorite that holds annotations must ask"
    assert site_hand_no in asked[0], "the question names the hand it is about"
    assert "note" in asked[0] and "tag" in asked[0] and "reviewed" in asked[0]
    bookmark = repo.get(first)
    assert bookmark is not None
    assert (bookmark.note, bookmark.tags, bookmark.review_status) == (
        "relance au turn — « hero call », second pair",
        ("Bluff",),
        "reviewed",
    )
    assert _flags(viewer) == ["★ AI SD", "AI SD"], "the row never lost its star"


def test_confirming_the_removal_deletes_the_bookmark_and_nothing_else(viewer, monkeypatch, database) -> None:
    from PySide6.QtWidgets import QMessageBox

    first, second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    repo.set_note(first, "hero call")
    repo.assign_tag(first, "bluff")
    viewer.reload_hands([first, second])

    cursor = database.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM Hands")
    hands_before = int(cursor.fetchone()[0])
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_bookmark_dialogs.QMessageBox.question",
        lambda *_a, **_k: QMessageBox.StandardButton.Yes,
    )

    assert viewer.toggle_favorite(first) is False

    assert repo.get(first) is None
    assert [tag.name for tag in repo.list_tags() if tag.name.casefold() == "bluff"] == ["Bluff"], (
        "the tag definition stays"
    )
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert int(cursor.fetchone()[0]) == hands_before, "the hand itself is untouched"
    assert _flags(viewer) == ["AI SD", "AI SD"]


def test_a_bare_favorite_is_removed_at_once_without_asking(viewer, monkeypatch) -> None:
    first, second = viewer.hand_ids
    HandBookmarkRepository(viewer.db).mark(first)
    viewer.reload_hands([first, second])

    def no_question(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("an unannotated favorite is removed without a question")

    monkeypatch.setattr("fpdb_3_legacy.hand_bookmark_dialogs.QMessageBox.question", no_question)

    assert viewer.toggle_favorite(first) is False  # the toggle stays one click
    assert not HandBookmarkRepository(viewer.db).is_marked(first)


def test_an_annotation_saved_while_the_question_was_open_is_not_destroyed(viewer, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    first, _second = viewer.hand_ids
    repo = HandBookmarkRepository(viewer.db)
    repo.mark(first)
    repo.set_note(first, "what the user was shown")
    viewer.reload_hands([first])
    warned: list[Any] = []

    def answer_after_saving_elsewhere(*_args: Any, **_kwargs: Any) -> QMessageBox.StandardButton:
        repo.set_note(first, "saved in the replayer meanwhile")
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr("fpdb_3_legacy.hand_bookmark_dialogs.QMessageBox.question", answer_after_saving_elsewhere)
    monkeypatch.setattr("fpdb_3_legacy.GuiHandViewer.QMessageBox.warning", lambda *a: warned.append(a))

    assert viewer.toggle_favorite(first) is None

    bookmark = repo.get(first)
    assert bookmark is not None
    assert bookmark.note == "saved in the replayer meanwhile", "the other window's edit survives"
    assert warned, "the user is told nothing was deleted"
    assert _flags(viewer) == ["★ AI SD"], "the star stays as it was"


def test_the_review_filter_keeps_its_own_row_above_the_paging(viewer) -> None:
    """The four states and the two pickers are a row of their own, above the paging (#976).

    Appended to the paging row they made it wider than the row #976 replaced, and in
    French they pushed the flag checkboxes past the right edge of a 1400px window.
    """
    row = viewer.review_bar.parentWidget()
    assert row is not None
    assert row.objectName() == "handViewerAnnotationRow"
    stack = row.parentWidget().layout()
    assert stack is not None
    assert [stack.itemAt(index).widget().objectName() for index in range(stack.count())] == [
        "handViewerAnnotationRow",
        "handViewerPagerRow",
    ]
    assert viewer.pagerBox.indexOf(viewer.review_bar) == -1, "the review filter left the paging row"
    assert viewer.pagerBox.indexOf(viewer.flag_tags) == -1
    assert viewer.pagerBox.indexOf(viewer.row_tags) == -1


def test_pager_flag_checkboxes_keep_their_full_width(viewer, qtbot) -> None:
    qtbot.addWidget(viewer)
    viewer.resize(1400, 820)
    viewer.show()
    QApplication.processEvents()

    checkboxes = (
        viewer.flagAllIn,
        viewer.flagShowdown,
        viewer.flagRunItTwice,
        viewer.flagCashout,
        viewer.flagBombPot,
        viewer.flagDoubleBoard,
    )
    for checkbox in checkboxes:
        assert checkbox.sizePolicy().horizontalPolicy() is QSizePolicy.Policy.Fixed
    for left, right in zip(checkboxes, checkboxes[1:]):
        assert not left.geometry().intersects(right.geometry()), f"{left.text()} overlaps {right.text()}"


def test_the_annotation_row_needs_no_scrolling_at_1400(viewer, qtbot) -> None:
    """At the audit's 1400px the whole row is in view: no control is pushed out (#976)."""
    qtbot.addWidget(viewer)
    viewer.resize(1400, 820)
    viewer.show()
    QApplication.processEvents()
    row = viewer.review_bar.parentWidget()

    assert row is not None
    assert row.width() <= viewer.pager_scroll.viewport().width(), "the annotation row is wider than the window"
    assert not viewer.pager_scroll.horizontalScrollBar().isVisible(), "the row had to scroll at 1400px"
    for control in (viewer.review_bar, viewer.flag_tags, viewer.row_tags):
        assert control.x() + control.width() <= row.width(), f"{type(control).__name__} hangs out of the annotation row"


def test_pager_row_stays_inside_its_scroll_content_at_1400(viewer, qtbot) -> None:
    from fpdb_3_legacy.ThemeManager import ThemeManager

    with application_state():
        assert ThemeManager().set_qt_material_theme("dark_teal.xml", save=False, apply_to_ui=True)
        qtbot.addWidget(viewer)
        viewer.resize(1400, 820)
        viewer.show()
        QApplication.processEvents()
        content = viewer.pager_scroll.widget()
        assert content is not None
        row = content.findChild(QWidget, "handViewerPagerRow")
        assert row is not None

        assert row.geometry().right() <= content.rect().right(), "pager row spills beyond its scroll content"


def test_pager_label_keeps_its_full_page_count_text(viewer, qtbot) -> None:
    qtbot.addWidget(viewer)
    viewer.all_handids = list(range(3332))
    viewer._update_pager()
    viewer.resize(1024, 640)
    viewer.show()
    QApplication.processEvents()

    assert viewer.pageLabel.width() >= viewer.pageLabel.sizeHint().width()


def test_open_viewer_selection_tracks_a_theme_change(viewer, qtbot) -> None:
    from fpdb_3_legacy.ThemeManager import ThemeManager

    theme_manager = ThemeManager()
    original_theme = theme_manager.get_qt_material_theme()

    try:
        assert theme_manager.set_qt_material_theme("light_blue.xml", save=False, apply_to_ui=False)
        qtbot.addWidget(viewer)
        assert viewer.reload_hands(viewer.hand_ids)
        viewer.resize(1400, 820)
        viewer.show()
        QApplication.processEvents()
        viewer.view.selectRow(0)
        assert theme_manager.set_qt_material_theme("dark_teal.xml", save=False, apply_to_ui=False)
        QApplication.processEvents()

        index = viewer.view.model().index(0, viewer.colnum["Flags"])
        rect = viewer.view.visualRect(index)
        image = viewer.view.viewport().grab().toImage()
        scale = image.devicePixelRatio()
        expected = QColor(theme_manager.get_legacy_palette()["selection"])
        actual = image.pixelColor(round((rect.right() - 8) * scale), round(rect.center().y() * scale))
        assert actual == expected, f"open viewer kept {actual.name()} after theme changed to {expected.name()}"
    finally:
        theme_manager.set_qt_material_theme(original_theme, save=False, apply_to_ui=False)
