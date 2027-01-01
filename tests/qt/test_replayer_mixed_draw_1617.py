"""Synthetic Omaha, Triple Draw and Hold’em tournament boundaries (#1617)."""

from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from tools.replayer_certification.hand_text import HandText, Table

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def mixed_draw_rotation():
    """Three invented hands with the same tournament and carried stacks."""
    stacks = {"alice": 5000, "bob": 5000}
    histories = []
    for number, game, button in (
        (96101, "Omaha Pot Limit", 1),
        (96102, "Triple Draw 2-7 Lowball Limit", 2),
        (96103, "Hold\u0027em No Limit", 1),
    ):
        table = Table(number, game, (50, 100), 2, button, tournament=99001617, mixed="8-Game")
        hand = HandText(table, stacks.copy())
        small, big = ("alice", "bob") if button == 1 else ("bob", "alice")
        hand.blinds(small, big, (50, 100))
        if number == 96102:
            hand.deal("2c 3d 4s 7h Kd", "*** DEALING HANDS ***")
            hand.call(small)
            hand.check(big)
            hand.draw_street("FIRST DRAW")
            hand.discard(big, 0)
            bob_kept = "5c 6d 8h Tc"
            assert set(hand.cards(bob_kept)).isdisjoint({"2c", "3d", "4s", "7h", "Kd", "9s"})
            hand.discard(small, 1, "Qd", bob_kept, "9s")
            hand.check(big)
            hand.bet(small, 100)
            hand.fold(big)
        else:
            hand.deal("As Ks Qh Jh" if number == 96101 else "Ah Kh")
            hand.call(small)
            hand.check(big)
            hand.flop_game_street("FLOP", "2h 3s 4c")
            hand.check(big)
            hand.bet(small, 100)
            hand.fold(big)
        hand.uncalled()
        histories.append(hand.collect([small]))
        stacks = hand.stacks
    return histories


@pytest.fixture
def mixed_rotation(qtbot, importer, fresh_db, legacy_config, tmp_path):
    path = tmp_path / "mixed-draw.txt"
    path.write_text("\n\n".join(mixed_draw_rotation()), encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 3
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT siteHandNo, id FROM Hands")
    ids = {int(number): pk for number, pk in cursor.fetchall()}
    widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [ids[n] for n in (96101, 96102, 96103)], db=fresh_db)
    qtbot.addWidget(widget)
    widget.resize(960, 720)
    widget.play_hand(0)
    widget.show()
    QApplication.processEvents()
    yield widget
    widget.close()


def test_mixed_draw_boundaries_clear_previous_hand(mixed_rotation):
    widget = mixed_rotation
    initial = {}
    for index in (0, 1, 2, 1, 0, 1, 2):
        widget.play_hand(index)
        assert widget._frame_on_screen() == 0
        first = widget._frame_from_state(widget.states[0])
        if index in initial:
            assert first == initial[index]
        else:
            initial[index] = first
        widget.stateSlider.setValue(widget.stateSlider.maximum())
        last = widget._frame_from_state(widget.states[widget._frame_on_screen()])
        if index == 1:
            assert first.base == "draw"
            assert not any(first.board.values()) and not any(last.board.values())
            assert all(len(player.holecards) == 5 for player in first.players)
        else:
            assert first.base == "hold"
            assert not any(first.board[street] for street in first.render_board)
            assert any(last.board[street] for street in last.render_board)
            assert all(len(player.holecards) == (4 if index == 0 else 2) for player in first.players)
        widget.select_frame(0)
        assert widget._frame_from_state(widget.states[widget._frame_on_screen()]) == first


def test_mixed_draw_linear_seek_and_hand_navigation_agree(mixed_rotation):
    widget = mixed_rotation
    for index in (0, 1, 2):
        widget.play_hand(index)
        linear = []
        for frame_index, _ in enumerate(widget.states):
            assert widget._frame_on_screen() == frame_index
            widget._clear_replay_animations(frame_index)
            QApplication.processEvents()
            linear.append(widget.canvas.grab().toImage())
            if frame_index + 1 < len(widget.states):
                widget.next_clicked(False)
        assert any(image != linear[0] for image in linear[1:])
        for frame_index in reversed(range(len(linear))):
            widget.select_frame(frame_index)
            QApplication.processEvents()
            assert widget.canvas.grab().toImage() == linear[frame_index]
            assert not widget._discard_anim and not widget._fold_anim

    widget.prev_hand_clicked()
    assert widget.handidx == 1
    assert widget._frame_on_screen() == 0
    widget.next_hand_clicked()
    assert widget.handidx == 2
    assert widget._frame_on_screen() == 0
    assert not widget._discard_anim and not widget._fold_anim
    assert not any(player.draw_badge for player in widget._frame_from_state(widget.states[0]).players)
    widget.prev_hand_clicked()
    widget.prev_hand_clicked()
    assert widget.handidx == 0
    assert widget._frame_on_screen() == 0


def test_draw_speed_and_seek_during_playback(mixed_rotation):
    """Speed changes and jumps must not leave a draw animation on another hand."""
    widget = mixed_rotation
    widget.play_hand(1)
    discard = next(
        index
        for index, step in enumerate(widget.replay_model.steps)
        if step.kind == "action" and step.action == "discards"
    )
    widget.select_frame(discard - 1)
    widget.stateSlider.setValue(discard - 1)
    widget.play_clicked(False)
    try:
        assert widget.playing and widget.playTimer.isActive()
        for speed in (0.5, 4.0, 2.0):
            widget.set_speed(speed)
            assert widget.playTimer.interval() == int(widget.ACTION_DELAY_MS / speed)
            assert widget.playing
        widget.increment_state()
        assert widget._frame_on_screen() == discard
        assert widget._discard_anim
        widget.select_frame(0)
        assert widget.playing and not widget._discard_anim
        widget.play_hand(2)
        assert widget.playing and widget._frame_on_screen() == 0
        assert not widget._discard_anim and not widget._fold_anim
        assert not any(player.draw_badge for player in widget._frame_from_state(widget.states[0]).players)
    finally:
        if widget.playing:
            widget.play_clicked(False)
    assert not widget.playTimer.isActive()
