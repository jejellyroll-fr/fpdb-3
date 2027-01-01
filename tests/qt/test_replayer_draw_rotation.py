"""Synthetic Draw replay and game rotation checks on the real Qt replayer."""

from __future__ import annotations

import copy
import re
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.GuiReplayer import GuiReplayer, Player
from fpdb_3_legacy.replay_context import STEP_ACTION
from fpdb_3_legacy.replay_render import build_replay_model, frame_from_state
from tools.replayer_certification.hand_text import HandText, Table
from tools.replayer_certification.hands import holdem_2max, plo5_6max, stud8_8max, triple_draw_6max

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def _synthetic_hands():
    draw = triple_draw_6max().replace("6-max Seat #6", "9-max Seat #9")
    seats = {1: 1, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9}
    draw = re.sub(r"(?m)^Seat ([1-6]):", lambda match: f"Seat {seats[int(match[1])]}:", draw)
    draw = draw.replace("dave: discards 2 cards", "dave: stands pat")
    # Give Dave a PAT on draw one and a two-card exchange on draw two.
    opening, later = draw.split("*** SECOND DRAW ***", 1)
    draw = opening + "*** SECOND DRAW ***" + later.replace("dave: stands pat", "dave: discards 2 cards", 1)
    walk = HandText(Table(7011, "Triple Draw 2-7 Lowball Limit", (100, 200), 2, 2), {"alice": 5000, "bob": 5000})
    walk.blinds("alice", "bob", (50, 100))
    walk.deal("2c 3d 4s 7h Kd", "*** DEALING HANDS ***")
    walk.fold("alice")
    walk.uncalled()
    all_in = HandText(
        Table(7012, "Triple Draw 2-7 Lowball Limit", (100, 200), 3, 3), {"alice": 5000, "bob": 5000, "carol": 300}
    )
    all_in.blinds("alice", "bob", (50, 100))
    all_in.deal("2c 3d 4s 7h Kd", "*** DEALING HANDS ***")
    all_in.raise_to("carol", 300)
    all_in.call("alice", "bob")
    all_in.draw_street("FIRST DRAW")
    all_in.discard("carol", 0)
    all_in.discard("alice", 1, "Kd", "2c 3d 4s 7h", "9s")
    all_in.discard("bob", 0)
    all_in.bet("alice", 200)
    all_in.call("bob")
    all_in.draw_street("SECOND DRAW")
    all_in.discard("carol", 0)
    all_in.discard("alice", 0)
    all_in.discard("bob", 1)
    all_in.bet("alice", 200)
    all_in.fold("bob")
    all_in.uncalled()
    all_in.showdown([("alice", "2c 3d 4s 7h 9s", "Lo: 9,7,4,3,2"), ("carol", "8d 6c 4h 3h 2s", "Lo: 8,6,4,3,2")])
    variants = []
    for number, game, cards, kept, thrown, replacement, marker in (
        (7013, "Single Draw 2-7 Lowball No Limit", "2c 3d 4s 7h Kd", "2c 3d 4s 7h", "Kd", "9s", "DRAW"),
        (7014, "Badugi Limit", "As 2c 3h 4d", "As 2c 3h", "4d", "5s", "FIRST DRAW"),
    ):
        hand = HandText(Table(number, game, (50, 100), 2, 1), {"alice": 5000, "bob": 5000})
        hand.blinds("alice", "bob")
        hand.deal(cards, "*** DEALING HANDS ***")
        hand.call("alice")
        hand.check("bob")
        hand.draw_street(marker)
        hand.discard("alice", 1, thrown, kept, replacement)
        hand.discard("bob", 0)
        hand.bet("alice", 100)
        hand.fold("bob")
        hand.uncalled()
        text = hand.collect(["alice"])
        variants.append(text.replace("*** DRAW ***\n", "") if number == 7013 else text)
    return (
        plo5_6max(),
        draw,
        holdem_2max(),
        stud8_8max().collect(["bob", "alice"]),
        walk.collect(["bob"]),
        all_in.collect(["alice"], ["alice"]),
        *variants,
    )


@pytest.fixture
def rotation(qtbot, importer, fresh_db, legacy_config, tmp_path):
    history = tmp_path / "rotation.txt"
    hands = _synthetic_hands()
    history.write_text("\n\n".join(hands), encoding="utf-8")
    importer.addImportFile(str(history), "PokerStars")
    assert importer.runImport()[0] == 8
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT siteHandNo, id FROM Hands")
    ids = {int(site): pk for site, pk in cursor.fetchall()}
    widget = GuiReplayer(
        legacy_config,
        fresh_db.sql,
        MagicMock(),
        [ids[i] for i in (7006, 7010, 7001, 7008, 7011, 7012, 7013, 7014)],
        db=fresh_db,
    )
    qtbot.addWidget(widget)
    widget.resize(960, 720)
    widget.play_hand(0)
    widget.show()
    QApplication.processEvents()
    yield widget
    widget.close()


def _action_indices(widget, action):
    return [i for i, step in enumerate(widget.replay_model.steps) if step.kind == STEP_ACTION and step.action == action]


def test_draw_animation_is_cancelled_by_direct_seek(rotation):
    rotation.play_hand(1)
    discard = _action_indices(rotation, "discards")[0]
    rotation.stateSlider.setValue(discard - 1)
    rotation.stateSlider.setValue(discard)
    assert rotation._discard_anim

    rotation.select_frame(0)
    assert not rotation._discard_anim
    assert not rotation._fold_anim


def test_draw_animation_is_cancelled_by_hand_change(rotation):
    rotation.play_hand(1)
    discard = _action_indices(rotation, "discards")[0]
    rotation.stateSlider.setValue(discard - 1)
    rotation.stateSlider.setValue(discard)
    assert rotation._discard_anim

    rotation.play_hand(2)
    assert not rotation._discard_anim
    assert not rotation._fold_anim
    assert rotation._frame_on_screen() == 0


def test_rotation_seek_and_reload_have_the_same_initial_state(rotation):
    for hand_index in (1, 0, 1, 2, 1):
        rotation.play_hand(hand_index)
        initial = rotation._frame_from_state(rotation.states[0])
        rotation.stateSlider.setValue(rotation.stateSlider.maximum())
        rotation.select_frame(0)
        assert rotation._frame_from_state(rotation.states[rotation._frame_on_screen()]) == initial
        if hand_index == 1:
            assert initial.base == "draw"
            assert not initial.render_board
            assert all(len(player.holecards) == 5 for player in initial.players)
        elif hand_index == 0:
            assert initial.base == "hold"
            assert initial.category == "5_omahahi"
            assert all(len(player.holecards) == 5 for player in initial.players)
        else:
            assert initial.base == "hold"
            assert all(len(player.holecards) == 2 for player in initial.players)


def test_three_way_exchange_badges_follow_seats_and_clear_on_walk(rotation):
    rotation.play_hand(1)
    counts = {
        "DRAWONE": {"alice": "D1", "dave": "PAT", "erin": "D1"},
        "DRAWTWO": {"alice": "D1", "dave": "D2", "erin": "D1"},
        "DRAWTHREE": {"alice": "PAT", "dave": "PAT"},
    }
    seen = {}
    visited = set()
    street = None
    for index, step in enumerate(rotation.replay_model.steps):
        if step.street != street:
            street = step.street
            seen = {}
        if step.kind == STEP_ACTION and step.action in {"discards", "stands pat"}:
            seen[step.actor] = counts[street][step.actor]
            visited.add((street, step.actor))
        frame = rotation._frame_from_state(rotation.states[index])
        assert {player.name: player.seat for player in frame.players} == {
            "alice": 1,
            "bob": 2,
            "carol": 4,
            "dave": 5,
            "erin": 7,
            "frank": 9,
        }
        badges = {player.name: player.draw_badge for player in frame.players if player.draw_badge}
        if step.kind == "end":
            assert not badges
        else:
            folded = {player.name for player in frame.players if player.action == "folds"}
            assert all(street in counts and name not in seen and name not in folded
                       for name, badge in badges.items() if badge == "D?")
            assert {name: badge for name, badge in badges.items() if badge != "D?"} == {
                name: badge for name, badge in seen.items() if name not in folded
            }
    assert visited == {(street, name) for street, actors in counts.items() for name in actors}

    rotation.play_hand(4)
    for state in rotation.states:
        assert not any(player.draw_badge for player in rotation._frame_from_state(state).players)
    assert not rotation._discard_anim and not rotation._fold_anim
    rotation.play_hand(1)
    assert not any(player.draw_badge for player in rotation._frame_from_state(rotation.states[0]).players)


def test_stud_showdown_downcards_are_not_visible_before_showdown(rotation):
    rotation.play_hand(3)
    for index, state in enumerate(rotation.states[:-1]):
        frame = rotation._frame_from_state(state)
        bob = next(player for player in frame.players if player.name == "bob")
        assert bob.holecards[:2] == ["0x", "0x"], (index, frame.street)
        if len(bob.holecards) == 7:
            assert bob.holecards[6] == "0x"
        assert bob.holecards[2] == "Kd"
    final = rotation._frame_from_state(rotation.states[-1])
    bob = next(player for player in final.players if player.name == "bob")
    assert bob.holecards[:2] == ["Kh", "7s"]
    fifth = next(i for i, step in enumerate(rotation.replay_model.steps) if step.street == "FIFTH")
    rotation.select_frame(fifth)
    frame = rotation._frame_from_state(rotation.states[fifth])
    assert rotation._current_action_summary(frame) == "Fifth street"


def test_five_card_stud_deals_one_card_per_street():
    hand = SimpleNamespace(
        gametype={"base": "stud", "category": "5_studhi"},
        hero="alice",
        actionStreets=["BLINDSANTES", "SECOND", "THIRD", "FOURTH", "FIFTH"],
        maxseats=6,
        join_holecards=lambda _name, asList: ["As", "2d", "3h", "4c", "5s"],
    )
    player = Player(hand, "alice", 100, 1)
    assert player.streetcards == {
        "SECOND": ["As", "2d"],
        "THIRD": ["As", "2d", "3h"],
        "FOURTH": ["As", "2d", "3h", "4c"],
        "FIFTH": ["As", "2d", "3h", "4c", "5s"],
    }


def test_stud_future_downcards_do_not_change_earlier_frames(rotation):
    rotation.play_hand(3)
    original = rotation.shared_hand
    changed = copy.copy(original)
    changed.holecards = copy.deepcopy(original.holecards)
    changed.holecards["THIRD"]["bob"][1] = ["Qs", "Qh"]
    replay = build_replay_model(changed, info="")
    for before, after in zip(rotation.states[:-1], replay.states[:-1], strict=True):
        assert frame_from_state(original, before) == frame_from_state(changed, after)
    assert frame_from_state(original, rotation.states[-1]) != frame_from_state(changed, replay.states[-1])


def test_stud_configured_hero_keeps_only_own_downcards_visible(rotation, monkeypatch):
    rotation.play_hand(3)
    hand = copy.copy(rotation.shared_hand)
    hand.hero = None
    monkeypatch.setattr("fpdb_3_legacy.GuiReplayer.Hand.hand_factory", lambda *args: hand)
    monkeypatch.setattr(rotation, "_resolve_hero", lambda _site: "alice")
    rotation.play_hand(3)
    frame = frame_from_state(hand, rotation.states[1])
    alice = next(player for player in frame.players if player.name == "alice")
    bob = next(player for player in frame.players if player.name == "bob")
    assert alice.holecards[:2] != ["0x", "0x"]
    assert bob.holecards[:2] == ["0x", "0x"]


def test_history_and_controls_follow_direct_selection(rotation):
    rotation.play_hand(1)
    rotation.history_clicked()
    history = rotation.history_dialog
    index = _action_indices(rotation, "discards")[0]
    rotation.select_frame(index)
    assert rotation.stateSlider.value() == 0
    assert history.current_entry().index == index
    assert rotation.streetButtons["DRAWONE"].property("streetActive")
    rotation.next_clicked(False)
    assert rotation._frame_on_screen() == index + 1
    rotation.prev_clicked(False)
    assert rotation._frame_on_screen() == index
    rotation.select_frame(index)
    # Choosing the entry at the slider's existing value must still move the view.
    rotation.stateSlider.setValue(0)
    rotation.select_frame(index)
    rotation.history_seek(0)
    assert rotation._frame_on_screen() == 0


def test_draw_actor_counts_seat_gaps_and_reload(rotation):
    rotation.play_hand(1)
    model = rotation.replay_model
    assert rotation._stored_table_size(rotation.shared_hand_id) == 9
    assert {p.name: p.seat for p in model.states[0].players.values()} == {
        "alice": 1,
        "bob": 2,
        "carol": 4,
        "dave": 5,
        "erin": 7,
        "frank": 9,
    }
    draws = [
        (i, step)
        for i, step in enumerate(model.steps)
        if step.kind == STEP_ACTION and step.action in {"discards", "stands pat"}
    ]
    dave = [(i, s) for i, s in draws if s.actor == "dave"]
    assert [(s.street, s.action) for _, s in dave] == [
        ("DRAWONE", "stands pat"),
        ("DRAWTWO", "discards"),
        ("DRAWTHREE", "stands pat"),
    ]
    frames = {}
    for i, step in draws:
        rotation.stateSlider.setValue(i)
        frame = rotation._frame_from_state(rotation.states[i])
        frames[i] = frame
        actor = next(p for p in frame.players if p.name == step.actor)
        assert actor.justacted
        assert all(not p.discard_count for p in frame.players if p.name != step.actor)
        if step.actor == "dave":
            assert actor.discard_count == (2 if step.street == "DRAWTWO" else 0)
            assert actor.holecards == ["0x"] * 5
        if step.actor == "alice" and step.street in {"DRAWONE", "DRAWTWO"}:
            assert len(actor.holecards) == len(set(actor.holecards)) == 5
            assert actor.discard_cards == (["Kd"] if step.street == "DRAWONE" else ["9s"])
    rotation.play_hand(1)  # reload through SQLite
    for i in reversed(list(frames)):
        rotation.select_frame(i)
        assert rotation._frame_from_state(rotation.states[rotation._frame_on_screen()]) == frames[i]


def test_discard_animation_progress_and_reverse_jump(rotation):
    rotation.play_hand(1)
    index = _action_indices(rotation, "discards")[0]
    rotation.stateSlider.setValue(index - 1)
    rotation.stateSlider.setValue(index)
    assert "alice" in rotation._discard_anim
    for fraction in (0.0, 0.5, 1.0):
        rotation._discard_anim["alice"] = time.monotonic() - fraction * rotation._FOLD_DURATION
        assert rotation._discard_progress("alice") == pytest.approx(fraction, abs=0.01)
    rotation.stateSlider.setValue(index - 1)
    assert not rotation._discard_anim
    rotation.stateSlider.setValue(index + 3)
    assert not rotation._discard_anim
    rotation.select_frame(index)
    assert not rotation._discard_anim


def test_draw_autoplay_speed_pause_and_direct_seek_agree(rotation):
    rotation.play_hand(1)
    steps = rotation.replay_model.steps
    expected = [rotation._frame_from_state(state) for state in rotation.states]
    draw = _action_indices(rotation, "discards")[0]
    rotation.autoPlayBox.setChecked(False)
    rotation.start_clicked(False)
    rotation.play_clicked(False)
    for speed in rotation.SPEEDS:
        rotation.set_speed(speed)
        assert rotation.playTimer.isActive()
        assert rotation.playTimer.interval() == int(rotation.ACTION_DELAY_MS / speed)
    for index in range(1, len(steps)):
        rotation.increment_state()
        assert rotation._frame_on_screen() == index
        assert rotation._frame_from_state(rotation.states[index]) == expected[index]
    rotation.increment_state()
    assert not rotation.playing and not rotation.playTimer.isActive()

    rotation.play_clicked(False)
    rotation.select_frame(draw)
    assert not rotation._discard_anim
    rotation.play_clicked(False)
    assert not rotation.playing and not rotation.playTimer.isActive()
    for index in (draw + 1, draw - 1, draw, 0):
        rotation.select_frame(index)
        assert rotation._frame_from_state(rotation.states[rotation._frame_on_screen()]) == expected[index]
        assert not rotation._discard_anim


def test_seek_before_post_draw_bet_shows_exchange_without_future_action(rotation):
    rotation.play_hand(1)
    steps = rotation.replay_model.steps
    draw = _action_indices(rotation, "discards")[0]
    index, bet = next((i, step) for i, step in enumerate(steps)
                      if i > draw and step.kind == STEP_ACTION and step.action == "bets")
    rotation.play_clicked(False)
    assert rotation.seek_before_action(bet.actions_applied, bet.actor)
    assert not rotation.playing
    assert rotation._frame_on_screen() == index - 1
    assert not rotation._discard_anim
    assert any(step.kind == STEP_ACTION and step.action == "discards" for step in steps[:index])
    assert rotation.replay_context().next_action.actor == bet.actor


def test_draw_walk_has_no_exchange_and_returns_blind_excess(rotation):
    rotation.play_hand(4)
    assert not _action_indices(rotation, "discards")
    assert not _action_indices(rotation, "stands pat")
    assert any(state.returned_now for state in rotation.states)
    for index in range(len(rotation.states)):
        rotation.select_frame(index)
        assert not rotation._discard_anim


def test_all_in_player_can_draw_before_another_players_bet(rotation):
    rotation.play_hand(5)
    steps = rotation.replay_model.steps
    pats = [(i, s) for i, s in enumerate(steps) if s.actor == "carol" and s.action == "stands pat"]
    assert [s.street for _, s in pats] == ["DRAWONE", "DRAWTWO"]
    for index, _ in pats:
        rotation.select_frame(index)
        frame = rotation._frame_from_state(rotation.states[index])
        carol = next(p for p in frame.players if p.name == "carol")
        assert carol.allin and carol.justacted and carol.action == "stands pat"
        bet = next(s for s in steps[index + 1 :] if s.action == "bets")
        assert bet.actor == "alice"
    assert not any(s.street == "DRAWTHREE" for s in steps)
    final = rotation._frame_from_state(rotation.states[-1])
    carol = next(p for p in final.players if p.name == "carol")
    assert set(carol.holecards) == {"8d", "6c", "4h", "3h", "2s"}


def test_single_draw_and_badugi_rotation(rotation):
    for hand_index, category, count in ((6, "27_1draw", 5), (7, "badugi", 4), (2, "holdem", 2)):
        rotation.play_hand(hand_index)
        assert rotation._frame_on_screen() == 0
        initial = rotation._frame_from_state(rotation.states[0])
        assert initial.category == category
        assert all(len(player.holecards) == count for player in initial.players)
        assert not initial.render_board
        if category != "holdem":
            draws = _action_indices(rotation, "discards")
            assert len(draws) == 1
            frame = rotation._frame_from_state(rotation.states[draws[0]])
            alice = next(p for p in frame.players if p.name == "alice")
            assert len(alice.holecards) == len(set(alice.holecards)) == count
            assert alice.discard_count == 1
            assert len(alice.discard_cards) == 1
            assert not any(s.street == "DRAWTWO" for s in rotation.replay_model.steps)
