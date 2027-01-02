"""Selecting a replay frame by index, without moving the playback slider (#1109).

The canvas used to read its state through ``stateSlider.value()``, so the only
way to choose a frame was to move the widget that draws it. These cases pin the
indexed selection that replaces it: the frame a direct selection reaches is the
frame the playback reaches, a seek out of order disturbs nothing around it, an
invalid index is refused, and an Open Face Chinese replay keeps its own path.

A hand played on several boards is one of the cases: it is stored with two
``Boards`` rows and replays as more frames, one per run street. Selecting among
those frames is what #1109 needed from this path, so ``Sample.txt`` and its two
boards are exercised here alongside the single-board games.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QBuffer, QIODevice

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.replay_context import STEP_ACTION, STEP_END, STEP_PHASE

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"

# One hand per game family the acceptance criteria name, plus a hand whose
# betting stops at preflop, and Open Face Chinese for the path that stays apart.
CASES = {
    "cash": "holdem/cash_nl_6max.txt",
    "tournament": "holdem/tournament_ko.txt",
    "stud": "stud/7stud.txt",
    "rit": "holdem/run_it_twice.txt",
    "split": "holdem/Sample.txt",
}

CHECKPOINTS = ("start", "phase", "action", "showdown")

OFC_ENTRY = {
    "site": "test",
    "hand_id": "ofc-1109",
    "game": {"base": "ofc"},
    "ofc_variant": {"variant": "ofcp"},
    "players": [
        {"name": "alice", "seat_idx": 0, "starting_stack": 100},
        {"name": "bob", "seat_idx": 1, "starting_stack": 100},
    ],
    "ofc_rounds": [
        {"round": 1, "player": "alice", "dealt": ["2c"], "placed": {}},
        {"round": 2, "player": "bob", "dealt": ["3c"], "placed": {}},
        {"round": 3, "player": "alice", "dealt": ["4c"], "placed": {}},
    ],
}


def _canvas_png(replayer) -> bytes:
    """The canvas exactly as it paints now, as PNG bytes.

    The table is deterministic offscreen with the dynamic HUD off, which is its
    default, and the hands used here never animate a fold on the frames they
    reach, so equal bytes mean the same frame was painted.
    """
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    replayer.canvas.grab().toImage().save(buffer, "PNG")
    return bytes(buffer.data())


def _frame_indices(model) -> dict[str, int]:
    """The four frames the acceptance criteria name, read off the step mapping.

    Start is the first state, the phase change is the first street the replay
    moves to, the action is the first one a player takes on that street without
    folding (a fold has its own case), and the showdown is the state the model
    ends the hand on.
    """
    phase = next(index for index, step in enumerate(model.steps) if index and step.kind == STEP_PHASE)
    action = next(
        index
        for index, step in enumerate(model.steps)
        if index > phase and step.kind == STEP_ACTION and step.action != "folds"
    )
    showdown = len(model.states) - 1
    return {"start": 0, "phase": phase, "action": action, "showdown": showdown}


@pytest.fixture
def make_replayer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    """Build a real offscreen replayer on one hand of a fixture file, or on an entry.

    Each call imports what it is given and points the replayer at the hand it
    just imported, so one test can hold two different games at once.
    """

    def build(relative: str | dict) -> GuiReplayer:
        if isinstance(relative, dict):
            entries = [relative]
        else:
            source = FIXTURES / relative
            copy = tmp_path / relative.replace("/", "_")
            copy.write_bytes(source.read_bytes())
            importer.addImportFile(str(copy), "PokerStars")
            importer.runImport()
            cursor = fresh_db.get_cursor()
            cursor.execute("SELECT MAX(id) FROM Hands")
            entries = [int(cursor.fetchone()[0])]
        widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), entries, db=fresh_db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        widgets.append(widget)
        return widget

    widgets: list[GuiReplayer] = []
    yield build
    for widget in widgets:
        widget.close()


@pytest.mark.parametrize("checkpoint", CHECKPOINTS)
@pytest.mark.parametrize("label", ("cash", "tournament", "stud"))
def test_a_direct_selection_reaches_the_state_the_playback_reaches(make_replayer, label, checkpoint) -> None:
    """Start, phase change, action and showdown: the same frame, by both routes."""
    replayer = make_replayer(CASES[label])
    index = _frame_indices(replayer.replay_model)[checkpoint]

    # What the existing playback path shows there, and the frame it builds.
    replayer.stateSlider.setValue(index)
    played_state = replayer.states[replayer.stateSlider.value()]
    played_frame = replayer._frame_from_state(played_state)
    played_is_final = replayer._is_final_frame(replayer.stateSlider.value())

    # Off that step first, so a selection that did nothing cannot pass.
    replayer.stateSlider.setValue(0)
    assert replayer._frame_on_screen() == 0

    replayer.select_frame(index)

    selected = replayer._frame_on_screen()
    assert selected == index
    assert replayer.stateSlider.value() == 0
    assert replayer.states[selected] is played_state
    assert replayer._frame_from_state(replayer.states[selected]) == played_frame
    assert replayer._is_final_frame(selected) == played_is_final


def test_the_canvas_paints_the_selected_frame_not_the_slider_value(make_replayer) -> None:
    """The paint path reads the selection: the slider still says 0 and the showdown is drawn."""
    replayer = make_replayer(CASES["cash"])
    last = len(replayer.states) - 1
    replayer.stateSlider.setValue(0)
    at_start = _canvas_png(replayer)

    replayer.select_frame(last)

    assert replayer.stateSlider.value() == 0
    selected = _canvas_png(replayer)
    assert selected != at_start, "the canvas still painted the frame the slider held"
    replayer.stateSlider.setValue(last)
    assert _canvas_png(replayer) == selected


def test_an_out_of_order_seek_leaves_the_slider_autoplay_hand_and_draft_alone(make_replayer) -> None:
    """A seek moves the frame and nothing else: no thumb, no playback, no note."""
    replayer = make_replayer(CASES["cash"])
    pane = replayer.review_pane
    repo = HandBookmarkRepository(replayer.db)
    repo.mark(replayer.shared_hand_id)
    pane.refresh()
    pane.note.setPlainText("the flop bet is too small")
    assert pane.dirty, "the draft must be unsaved for this case to mean anything"

    replayer.stateSlider.setValue(len(replayer.states) - 3)
    replayer.play_clicked(True)
    assert replayer.playing
    replayer.stateSlider.setSliderDown(True)  # the thumb is being dragged
    slider_value = replayer.stateSlider.value()
    hand_before = replayer.handidx
    stored_before = replayer.shared_hand_id
    playing_interval = replayer.playTimer.interval()

    replayer.select_frame(1)  # out of order, and far from where the slider sits

    assert replayer._frame_on_screen() == 1
    assert replayer.stateSlider.value() == slider_value
    assert replayer.stateSlider.isSliderDown()
    assert replayer.playing
    assert replayer.playTimer.isActive()
    assert replayer.playTimer.interval() == playing_interval
    assert replayer.handidx == hand_before
    assert replayer.shared_hand_id == stored_before
    assert pane.note.toPlainText() == "the flop bet is too small"
    assert pane.dirty


def test_a_seek_does_not_start_a_paused_playback(make_replayer) -> None:
    """Out of order means only the frame: a paused replayer stays paused."""
    replayer = make_replayer(CASES["cash"])
    assert not replayer.playing

    replayer.select_frame(len(replayer.states) - 1)

    timer = getattr(replayer, "playTimer", None)
    assert not replayer.playing
    assert timer is None or not timer.isActive()
    assert replayer.playPauseButton.text() == "Play"


def test_selecting_the_same_frame_again_changes_nothing(make_replayer) -> None:
    """Repeated selection is idempotent, and comes back to the same painted frame."""
    replayer = make_replayer(CASES["cash"])
    index = _frame_indices(replayer.replay_model)["showdown"]

    replayer.select_frame(index)
    once = _canvas_png(replayer)
    for _ in range(3):
        replayer.select_frame(index)
        assert replayer._frame_on_screen() == index
        assert _canvas_png(replayer) == once

    for other in (0, 5, index):  # away and back
        replayer.select_frame(other)
    assert replayer._frame_on_screen() == index
    assert _canvas_png(replayer) == once


@pytest.mark.parametrize("label", ("cash", "rit", "stud", "split"))
def test_every_frame_of_the_hand_can_be_selected(make_replayer, label) -> None:
    """The whole step mapping is selectable, the last frame included.

    This is what a hand played on more than one board needs from the selection:
    its numbered streets are simply more frames, both runs' boards among them.
    """
    replayer = make_replayer(CASES[label])
    model = replayer.replay_model
    assert len(model.steps) == len(model.states)

    for index, step in enumerate(model.steps):
        replayer.select_frame(index)
        assert replayer._frame_on_screen() == index
        assert replayer._is_final_frame(index) == (step.kind == STEP_END)
        played = replayer._frame_from_state(model.states[index])
        assert replayer._frame_from_state(replayer.states[replayer._frame_on_screen()]) == played


def test_a_split_board_hand_replays_both_runs_and_bets_them_once(make_replayer) -> None:
    """Both boards come out, and each street's betting is shown once (#1162).

    Split Hold'em deals two boards and bets them together, so the second run's
    streets carry cards only. The pot on the first river is the one the summary
    writes, $69.82: a doubled import would count the flop and turn betting
    twice and report $124.64.
    """
    replayer = make_replayer(CASES["split"])
    model = replayer.replay_model

    phases = [step.street for step in model.steps if step.kind == STEP_PHASE]
    assert phases[-6:] == ["FLOP1", "TURN1", "RIVER1", "FLOP2", "TURN2", "RIVER2"]
    assert model.states[-1].renderBoard == set(phases[-6:])

    betting = [step.street for step in model.steps if step.kind == STEP_ACTION and step.action in ("bets", "calls")]
    # The preflop call, then one bet and one call on each postflop street. Read
    # from both boards, every one of them would appear twice.
    assert betting == ["PREFLOP", "FLOP1", "FLOP1", "TURN1", "TURN1"]

    river = next(index for index, step in enumerate(model.steps) if step.street == "RIVER1" and step.kind == STEP_PHASE)
    assert model.states[river].pot == Decimal("69.82")


def test_a_folded_player_is_selected_as_the_playback_shows_it(make_replayer) -> None:
    """A fold frame: the player who folded is drawn folded, from either route."""
    replayer = make_replayer(CASES["cash"])
    model = replayer.replay_model
    fold_index = next(
        index for index, step in enumerate(model.steps) if step.kind == STEP_ACTION and step.action == "folds"
    )
    folder = model.steps[fold_index].actor

    replayer.stateSlider.setValue(fold_index)
    played = replayer._frame_from_state(replayer.states[replayer.stateSlider.value()])
    assert next(player for player in played.players if player.name == folder).action == "folds"

    replayer.stateSlider.setValue(0)
    replayer.select_frame(fold_index)

    selected = replayer._frame_from_state(replayer.states[replayer._frame_on_screen()])
    assert selected == played
    assert next(player for player in selected.players if player.name == folder).action == "folds"


@pytest.mark.parametrize(
    ("index", "error"),
    [
        (-1, IndexError),
        (10**6, IndexError),
        (None, TypeError),
        (1.5, TypeError),
        ("2", TypeError),
        (True, TypeError),
    ],
)
def test_an_invalid_index_is_refused(make_replayer, index, error) -> None:
    """Refused, never clamped: a bad index leaves the frame on screen where it was."""
    replayer = make_replayer(CASES["cash"])
    replayer.select_frame(2)
    before = _canvas_png(replayer)

    with pytest.raises(error):
        replayer.select_frame(index)

    assert replayer._frame_on_screen() == 2
    assert replayer.stateSlider.value() == 0
    assert _canvas_png(replayer) == before


def test_an_index_past_the_last_frame_is_refused(make_replayer) -> None:
    """The end of the hand is reachable, one past it is not."""
    replayer = make_replayer(CASES["cash"])
    last = len(replayer.states) - 1
    assert replayer.replay_model.steps[last].kind == STEP_END

    replayer.select_frame(last)
    assert replayer._is_final_frame(last)
    with pytest.raises(IndexError):
        replayer.select_frame(last + 1)


def test_an_ofc_replay_keeps_selecting_its_round_through_the_slider(make_replayer) -> None:
    """The OFC path is separate: a frame index is a no-op there, a bad one still refused."""
    replayer = make_replayer(OFC_ENTRY)
    assert replayer.replay_mode == "ofc"
    replayer.stateSlider.setValue(1)
    painted = _canvas_png(replayer)

    replayer.select_frame(len(replayer.states) - 1)  # a valid frame other than the slider's

    assert replayer.stateSlider.value() == 1
    assert _canvas_png(replayer) == painted, "the OFC canvas must not follow a frame index"
    with pytest.raises(IndexError):
        replayer.select_frame(len(replayer.states))


def test_a_seek_moves_the_inspector_to_the_frame_on_screen(make_replayer) -> None:
    """The panel beside the table explains the selected frame, not the slider's.

    Without this, a direct seek left the inspector describing the frame the
    slider still held: a later-street frame was explained with preflop odds.
    """
    replayer = make_replayer(CASES["cash"])
    index = _frame_indices(replayer.replay_model)["action"]

    # What the playback path puts in the inspector at that step.
    replayer.stateSlider.setValue(index)
    played_label = replayer.inspector.step_label.text()
    played_timeline = len(replayer._inspector_timeline())
    played_preflop_actions = replayer.preflop_actions_shown()

    # Off that step, so a panel that did nothing cannot pass.
    replayer.stateSlider.setValue(0)
    start_label = replayer.inspector.step_label.text()
    assert start_label != played_label

    replayer.select_frame(index)

    assert replayer.stateSlider.value() == 0
    assert replayer.inspector.step_label.text() == played_label
    assert len(replayer._inspector_timeline()) == played_timeline
    assert replayer.preflop_actions_shown() == played_preflop_actions
