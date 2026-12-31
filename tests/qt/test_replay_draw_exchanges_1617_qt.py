"""Draw exchange markers and animations on the real Qt replayer (#1617)."""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import replay_render
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.replay_context import STEP_ACTION
from fpdb_3_legacy.replay_render import RenderOptions, render_frame_image

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

ROOT = Path(__file__).resolve().parents[2]
SOURCES = (
    (ROOT / "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt", "KingsClub"),
    (ROOT / "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt", "Merge"),
    (ROOT / "regression-test-files/cash/Stars/Flop/2025-NL-uncalled-bet.txt", "PokerStars"),
)


@pytest.fixture
def stored(importer, fresh_db, tmp_path):
    ids = []
    for source, site in SOURCES:
        if not source.exists():
            pytest.skip(f"missing fixture {source.name}")
        path = tmp_path / source.name
        shutil.copy(source, path)
        importer.addImportFile(str(path), site)
        importer.runImport()
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT id FROM Hands ORDER BY id DESC LIMIT 1")
        ((hand_id,),) = cursor.fetchall()
        ids.append(hand_id)
    return ids


@pytest.fixture
def replayer(qtbot, stored, fresh_db, legacy_config):
    widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), stored[:3], db=fresh_db)
    qtbot.addWidget(widget)
    widget.resize(960, 720)
    widget.play_hand(0)
    widget.show()
    QApplication.processEvents()
    yield widget
    widget.close()


def _index(widget, action_no):
    return next(
        i
        for i, step in enumerate(widget.replay_model.steps)
        if step.kind == STEP_ACTION and step.actions_applied == action_no
    )


def _badges(widget, index):
    frame = widget._frame_from_state(widget.states[index])
    return {player.name: player.draw_badge for player in frame.players if player.draw_badge}


def test_seek_and_linear_playback_show_the_same_exchange(replayer):
    target = _index(replayer, 35)  # Hero bets, before Player3's fold (action 36)
    for index in range(target + 1):
        replayer.stateSlider.setValue(index)
    linear = replayer._frame_from_state(replayer.states[replayer._frame_on_screen()])
    replayer.select_frame(0)
    replayer.select_frame(target)
    assert replayer._frame_on_screen() == target
    assert replayer._frame_from_state(replayer.states[target]) == linear
    assert _badges(replayer, target) == {"Player3": "D1", "Hero": "PAT"}
    assert not replayer.states[target].players["Player3"].folded


def test_discard_animation_is_cancelled_by_seek_back_and_hand_change(replayer):
    hero_draw = _index(replayer, 19)
    replayer.select_frame(hero_draw - 1)
    replayer.stateSlider.setValue(hero_draw)
    assert "Hero" in replayer._discard_anim
    replayer.select_frame(hero_draw - 1)  # back
    assert not replayer._discard_anim
    replayer.stateSlider.setValue(hero_draw)
    replayer.stateSlider.setValue(hero_draw + 1)  # forward onto a bet: no stale toss
    assert not replayer._discard_anim
    replayer.select_frame(hero_draw - 1)
    replayer.stateSlider.setValue(hero_draw)
    assert replayer._discard_anim
    replayer.play_hand(1)
    assert not replayer._discard_anim and not replayer._fold_anim
    assert replayer._frame_on_screen() == 0
    assert _badges(replayer, 0) == {}


def test_hand_change_clears_exchange_markers_and_non_draw_control_has_none(replayer):
    replayer.select_frame(_index(replayer, 21))
    assert _badges(replayer, replayer._frame_on_screen())
    replayer.play_hand(2)
    assert replayer.replay_model.hand.gametype["base"] == "hold"
    assert all(not _badges(replayer, index) for index in range(len(replayer.states)))
    replayer.play_hand(0)
    assert _badges(replayer, 0) == {}


@pytest.mark.usefixtures("qapp")
def test_offscreen_render_draws_markers_and_discards_deterministically(stored, legacy_config, fresh_db, monkeypatch):
    hand = hand_factory(stored[0], legacy_config, fresh_db)
    model = replay_render.build_replay_model(hand, info="")
    hero_draw = next(i for i, s in enumerate(model.steps) if s.kind == STEP_ACTION and s.actions_applied == 19)
    options = RenderOptions(logical_width=960, logical_height=640, locale="")

    def render(index, progress=None, opts=options):
        if progress is not None:
            opts = RenderOptions(logical_width=960, logical_height=640, locale="", discard_progress={"Hero": progress})
        return render_frame_image(hand, index, opts).image

    start, middle, end = render(hero_draw, 0.0), render(hero_draw, 0.5), render(hero_draw, 1.0)
    assert render(hero_draw, 0.5) == middle  # same inputs, same pixels
    assert start != middle != end
    with_markers = render(hero_draw + 1)
    monkeypatch.setattr(replay_render, "exchange_support", lambda _hand: "disabled_for_test")
    assert render(hero_draw + 1) != with_markers


@pytest.mark.usefixtures("qapp")
def test_drawn_cards_arrive_at_deterministic_start_middle_and_end(stored, legacy_config, fresh_db):
    from fpdb_3_legacy.replay_scene import ReplayScenePainter

    hand = hand_factory(stored[0], legacy_config, fresh_db)
    model = replay_render.build_replay_model(hand, info="")
    hero_draw = next(i for i, s in enumerate(model.steps) if s.kind == STEP_ACTION and s.actions_applied == 19)

    def render(progress=None):
        extra = {} if progress is None else {"discard_progress": {"Hero": progress}}
        options = RenderOptions(logical_width=960, logical_height=640, locale="", **extra)
        return render_frame_image(hand, hero_draw, options).image

    still = render()
    waiting, leaving, middle, landed = render(0.2), render(0.35), render(0.7), render(1.0)
    assert ReplayScenePainter.arrival_progress(0.2) == 0.0
    assert 0.0 < ReplayScenePainter.arrival_progress(0.7) < 1.0
    assert ReplayScenePainter.arrival_progress(1.0) == 1.0
    assert render(0.7) == middle  # same progress, same pixels
    assert waiting != middle != landed and waiting != still
    # Landed, the frame is the still frame: no card twice, no card missing.
    assert landed == still
    assert leaving != still


def test_a_seek_shows_drawn_cards_already_in_place(replayer):
    hero_draw = _index(replayer, 19)
    replayer.select_frame(hero_draw - 1)
    replayer.stateSlider.setValue(hero_draw)
    assert replayer._discard_progress("Hero") is not None  # stepping forward animates
    replayer.select_frame(0)
    replayer.select_frame(hero_draw)
    assert replayer._discard_progress("Hero") is None  # a jump shows the end state


# -- second slice: the synthetic 2-7 rotation of #1642 (D13, M02) -----------------------------------------------------

from tests.qt.test_replayer_draw_rotation import rotation  # noqa: E402,F401  # the fixture, reused as it is


def _step_of(widget, actor, action, street):
    return next(
        i
        for i, step in enumerate(widget.replay_model.steps)
        if step.kind == STEP_ACTION and (step.actor, step.action, step.action_street) == (actor, action, street)
    )


def test_all_in_exchange_then_next_wager_by_another_actor(rotation):  # noqa: F811
    rotation.play_hand(5)  # 2-7 Triple Draw, carol all-in before the first draw
    exchange = _step_of(rotation, "carol", "stands pat", "DRAWONE")
    rotation.select_frame(exchange)
    frame = rotation._frame_from_state(rotation.states[exchange])
    carol = next(player for player in frame.players if player.name == "carol")
    assert carol.allin and carol.draw_badge == "PAT"
    assert rotation.replay_context(exchange - 1).decision is None  # an exchange is no wager
    wager = _step_of(rotation, "alice", "bets", "DRAWONE")
    rotation.select_frame(wager - 1)
    context = rotation.replay_context(wager - 1)
    assert context.next_action.actor == "alice" and context.next_action.kind == "decision"
    assert _badges(rotation, wager - 1) == {"carol": "PAT", "alice": "D1", "bob": "PAT"}
    assert not rotation._discard_anim


def test_game_boundary_forward_and_back_leaves_no_exchange_marker(rotation):  # noqa: F811
    rotation.play_hand(1)  # 2-7 Triple Draw
    rotation.select_frame(rotation.stateSlider.maximum() - 1)
    assert any(_badges(rotation, index) for index in range(len(rotation.states)))
    rotation.play_hand(2)  # Hold'em
    assert all(not _badges(rotation, index) for index in range(len(rotation.states)))
    rotation.play_hand(1)
    assert rotation._frame_on_screen() == 0 and _badges(rotation, 0) == {}
    assert not rotation._discard_anim
