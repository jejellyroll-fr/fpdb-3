"""Continuous playback through a hand list, speed presets and the tournament row sync."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiReplayer import GuiReplayer

pytestmark = pytest.mark.qt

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
    replayer.activateWindow()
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
