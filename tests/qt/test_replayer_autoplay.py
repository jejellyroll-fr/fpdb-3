"""Continuous playback through a hand list, speed presets and the tournament row sync."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QSortFilterProxyModel, Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QApplication, QTableView

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"


@pytest.fixture
def hand_id(importer, fresh_db, tmp_path):
    source = FIXTURES / "holdem" / "cash_nl_6max.txt"
    copy = tmp_path / source.name
    copy.write_bytes(source.read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    return cursor.fetchone()[0]


@pytest.fixture
def replayer(qtbot, hand_id, fresh_db, legacy_config):
    # The same stored hand three times: a list long enough to move through.
    widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id] * 3, db=fresh_db)
    qtbot.addWidget(widget)
    widget.play_hand(0)
    yield widget
    widget.close()


def finish_hand(replayer) -> None:
    replayer.stateSlider.setValue(replayer.stateSlider.maximum())


def test_auto_play_pauses_on_the_finished_hand_then_loads_the_next(replayer) -> None:
    replayer.play_clicked(False)
    finish_hand(replayer)

    replayer.increment_state()
    assert replayer.handidx == 0
    assert replayer.playTimer.interval() == GuiReplayer.SHOWDOWN_DELAY_MS

    replayer.increment_state()
    assert replayer.handidx == 1
    assert replayer.stateSlider.value() == 0
    assert replayer.playing
    assert replayer.playTimer.interval() == GuiReplayer.ACTION_DELAY_MS


def test_playback_stops_at_the_end_of_the_hand_without_auto_play(replayer) -> None:
    replayer.autoPlayBox.setChecked(False)
    replayer.play_clicked(False)
    finish_hand(replayer)

    replayer.increment_state()

    assert replayer.handidx == 0
    assert not replayer.playing
    assert not replayer.playTimer.isActive()


@pytest.mark.parametrize(
    ("dialog", "open_dialog"),
    [
        ("fpdb_3_legacy.GuiReplayer.HandShareDialog", "share_clicked"),
        ("fpdb_3_legacy.GuiReplayer.HandReviewDialog", "review_clicked"),
        ("fpdb_3_legacy.tourney_payouts_dialog.TourneyPayoutsDialog", "payouts_clicked"),
    ],
)
def test_opening_a_dialog_pauses_playback(replayer, monkeypatch, dialog, open_dialog) -> None:
    opened = MagicMock()
    opened.return_value.changed = False
    monkeypatch.setattr(dialog, opened)
    replayer.shared_tourney_id = 1
    replayer.play_clicked(False)

    getattr(replayer, open_dialog)()

    opened.return_value.exec.assert_called_once_with()
    assert not replayer.playing
    assert not replayer.playTimer.isActive()


def test_a_hand_that_cannot_be_loaded_pauses_on_the_one_shown(replayer, hand_id) -> None:
    given = [hand_id, hand_id + 1000, hand_id]
    replayer.handlist = given
    replayer.play_clicked(False)

    replayer.next_hand_clicked()

    assert not replayer.playing
    assert replayer.handidx == 0
    assert replayer.handlist == [hand_id, hand_id]
    assert len(given) == 3
    assert replayer._header_prefix().startswith("Hand 1/2  ·  ")

    replayer.next_hand_clicked()
    assert replayer.handidx == 1
    assert replayer.shared_hand_id == hand_id


def test_playback_stops_after_the_last_hand(replayer) -> None:
    replayer.play_hand(2)
    replayer.play_clicked(False)
    finish_hand(replayer)

    replayer.increment_state()

    assert not replayer.playing


def test_changing_hand_during_the_showdown_pause_skips_nothing(replayer) -> None:
    replayer.play_clicked(False)
    finish_hand(replayer)
    replayer.increment_state()  # now holding on the finished hand

    replayer.next_hand_clicked()
    replayer.increment_state()

    assert replayer.handidx == 1
    assert replayer.stateSlider.value() == 1
    assert replayer.playTimer.interval() == GuiReplayer.ACTION_DELAY_MS


def test_hand_buttons_stop_at_both_ends(replayer) -> None:
    assert not replayer.prevHandButton.isEnabled()
    replayer.prev_hand_clicked()
    assert replayer.handidx == 0

    replayer.play_hand(2)
    assert not replayer.nextHandButton.isEnabled()
    replayer.next_hand_clicked()
    assert replayer.handidx == 2


def test_hand_controls_are_hidden_for_a_single_hand(replayer, hand_id) -> None:
    assert replayer.autoPlayBox.isVisible()
    replayer.handlist = [hand_id]
    replayer.play_hand(0)

    assert not replayer.autoPlayBox.isVisible()
    assert not replayer.nextHandButton.isVisible()


@pytest.mark.parametrize(
    ("key", "speed"), [(Qt.Key.Key_1, 0.5), (Qt.Key.Key_2, 1.0), (Qt.Key.Key_3, 2.0), (Qt.Key.Key_4, 4.0)]
)
def test_number_keys_set_the_speed(qtbot, replayer, key, speed) -> None:
    replayer.play_clicked(False)

    qtbot.keyClick(replayer, key)

    assert replayer.speed_multiplier == speed
    assert replayer.speedButtons[speed].property("streetActive")
    assert replayer.playTimer.interval() == int(GuiReplayer.ACTION_DELAY_MS / speed)


def test_arrow_keys_work_with_the_focus_on_a_child_widget(qtbot, replayer) -> None:
    replayer.show()
    qtbot.waitExposed(replayer)
    replayer.activateWindow()
    QApplication.setActiveWindow(replayer)  # the offscreen platform cannot activate a native window itself
    qtbot.waitUntil(replayer.isActiveWindow)
    replayer.showCards.setFocus()

    qtbot.keyClick(replayer.showCards, Qt.Key.Key_Right)
    qtbot.keyClick(replayer.showCards, Qt.Key.Key_Up)

    assert replayer.handidx == 1


def test_closing_the_replayer_stops_playback(replayer) -> None:
    replayer.play_clicked(False)

    replayer.close()

    assert not replayer.playing
    assert not replayer.playTimer.isActive()


def test_each_hand_shown_is_announced(qtbot, replayer, hand_id) -> None:
    with qtbot.waitSignal(replayer.hand_changed) as signal:
        replayer.next_hand_clicked()

    assert signal.args == [hand_id]


def test_header_and_felt_name_the_hand(replayer) -> None:
    assert replayer._header_prefix().startswith("Hand 1/3  ·  ")
    assert replayer._felt_game_label() == "Hold'em"

    replayer.replay_model.hand.gametype["limitType"] = "fl"
    assert replayer._felt_game_label() == "Limit Hold'em"
    replayer.replay_model.hand.gametype["category"] = "razz"
    assert replayer._felt_game_label() == "Razz"


def test_the_table_paints_on_the_showdown_frame(replayer) -> None:
    finish_hand(replayer)

    assert not replayer.canvas.grab().isNull()
    assert replayer.chips is not None


def _table_viewer(qapp, rows=200, columns=15):
    """A viewer reduced to a real sorted and filtered table, HandId in column 11."""
    model = QStandardItemModel()
    for row in range(rows):
        items = [QStandardItem(f"{row}-{column}") for column in range(columns)]
        items[11] = QStandardItem(str(1000 + row))
        for item in items:
            item.setData(row, Qt.ItemDataRole.UserRole)
        model.appendRow(items)
    proxy = QSortFilterProxyModel()
    proxy.setSourceModel(model)
    proxy.setSortRole(Qt.ItemDataRole.UserRole)
    view = QTableView()
    view.setModel(proxy)
    view.resize(400, 300)
    view.show()
    qapp.processEvents()
    viewer = SimpleNamespace(colnum={"HandId": 11}, model=model, filterModel=proxy, view=view,
                             all_handids=list(range(1000, 1000 + rows)), page_size=rows, page=0)
    return viewer


@pytest.mark.parametrize("hidden", [False, True])
def test_the_row_of_the_replayed_hand_is_selected_and_shown(qapp, hidden) -> None:
    viewer = _table_viewer(qapp)
    viewer.view.setColumnHidden(11, hidden)

    TourHandViewer._select_hand_row(viewer, 1150)
    qapp.processEvents()

    assert [index.row() for index in viewer.view.selectionModel().selectedRows()] == [150]
    assert viewer.view.verticalScrollBar().value() > 0
    assert viewer.view.horizontalScrollBar().value() == 0
    viewer.view.close()


def test_a_hand_missing_from_the_table_selects_nothing(qapp) -> None:
    viewer = _table_viewer(qapp, rows=3)

    TourHandViewer._select_hand_row(viewer, 99)

    assert not viewer.view.selectionModel().hasSelection()
    viewer.view.close()


def test_the_replayer_gets_the_hands_as_the_table_shows_them(qapp) -> None:
    viewer = _table_viewer(qapp, rows=4)
    viewer.filterModel.sort(0, Qt.SortOrder.DescendingOrder)
    viewer.filterModel.setFilterRegularExpression("^(?!1-)")  # row 1 is filtered out

    assert TourHandViewer.displayed_hand_ids(viewer) == [1003, 1002, 1000]
    viewer.view.close()
