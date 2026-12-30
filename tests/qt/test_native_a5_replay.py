"""Native A-5 histories through import, SQLite reload and the Qt replay timeline.

The expectations below are transcribed from the pinned source histories.
Merge's zero is an observed count, not proof of a voluntary stand pat.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.MergeToFpdb import Merge
from fpdb_3_legacy.replay_context import STEP_ACTION

ROOT = Path(__file__).resolve().parents[2]
SOURCES = (
    (
        "KingsClub",
        ROOT / "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt",
        KingsClub,
        37581342,
        {"Player0": 1, "Player1": 2, "Player2": 3, "Player3": 4, "Player4": 5, "Hero": 7},
        7,
        [
            (17, "DRAWONE", "Player2", "discards", 2),
            (18, "DRAWONE", "Player3", "stands pat", 0),
            (19, "DRAWONE", "Hero", "discards", 1),
            (24, "DRAWTWO", "Player2", "discards", 1),
            (25, "DRAWTWO", "Player3", "stands pat", 0),
            (26, "DRAWTWO", "Hero", "discards", 1),
            (32, "DRAWTHREE", "Player3", "discards", 1),
            (33, "DRAWTHREE", "Hero", "stands pat", 0),
        ],
        [
            ("Jd", "2d Ah 4s 5s As"),
            ("As", "2d Ah 4s 5s 6h"),
        ],
        [
            ("Player2", "checks"),
            ("Player3", "bets"),
            ("Hero", "calls"),
            ("Player2", "calls"),
            ("Player2", "checks"),
            ("Player3", "bets"),
            ("Hero", "raises"),
            ("Player2", "folds"),
            ("Player3", "calls"),
            ("Player3", "checks"),
            ("Hero", "bets"),
            ("Player3", "folds"),
        ],
    ),
    (
        "Merge",
        ROOT / "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt",
        Merge,
        3399761133,
        {"Hero": 2, "Player2": 3, "Player3": 4, "Player4": 5},
        2,
        [
            (7, "DRAWONE", "Player3", "discards", 1),
            (8, "DRAWONE", "Hero", "discards", 2),
            (11, "DRAWTWO", "Player3", "discards", 1),
            (12, "DRAWTWO", "Hero", "discards", 1),
            (16, "DRAWTHREE", "Player3", "discards", 0),
            (17, "DRAWTHREE", "Hero", "discards", 1),
        ],
        [
            ("", "6c 3c Ad 2s 9s"),
            ("", "6c 3c Ad 2s 2h"),
            ("", "6c 3c Ad 2s 8h"),
        ],
        [
            ("Player3", "checks"),
            ("Hero", "checks"),
            ("Player3", "checks"),
            ("Hero", "bets"),
            ("Player3", "calls"),
            ("Player3", "checks"),
            ("Hero", "bets"),
            ("Player3", "calls"),
        ],
    ),
)
pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize(
    ("site", "source", "parser", "external_id", "seats", "button", "draws", "hero_cards", "bets"),
    SOURCES,
    ids=["KingsClub", "Merge"],
)
def test_native_draw_seats_and_seek(
    qtbot, importer, fresh_db, legacy_config, site, source, parser, external_id, seats, button, draws, hero_cards, bets
):
    (parsed,) = parser(config=legacy_config, in_path=str(source), autostart=True).getProcessedHands()
    assert int(parsed.handid) == external_id
    assert {p[1]: p[0] for p in parsed.players} == seats
    assert parsed.buttonpos == button

    importer.addImportFile(str(source), site)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    ((hand_id, stored_external_id),) = cursor.fetchall()
    assert int(stored_external_id) == external_id

    widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(widget)
    widget.play_hand(0)
    widget.show()
    QApplication.processEvents()
    assert widget.shared_hand.buttonpos == button
    assert {p.name: p.seat for p in widget.states[0].players.values()} == seats
    steps = widget.replay_model.steps
    draw_steps = [
        (i, s) for i, s in enumerate(steps) if s.kind == STEP_ACTION and s.action in {"discards", "stands pat"}
    ]
    assert [(s.actions_applied, s.street, s.actor, s.action) for _, s in draw_steps] == [d[:4] for d in draws]
    betting = [
        (s.actor, s.action)
        for s in steps
        if s.kind == STEP_ACTION
        and s.street in {"DRAWONE", "DRAWTWO", "DRAWTHREE"}
        and s.action in {"checks", "bets", "calls", "raises", "folds"}
    ]
    assert betting == bets
    # A revealed or mucked opponent holding must not appear during play.
    for state in widget.states[:-1]:
        frame = widget._frame_from_state(state)
        assert all(p.holecards == ["0x"] * 5 for p in frame.players if p.name != "Hero")

    frames = _check_draw_frames(widget, seats, draws, hero_cards, draw_steps)
    if site == "Merge":
        final = widget._frame_from_state(widget.states[-1])
        hero = next(p for p in final.players if p.name == "Hero")
        assert set(hero.holecards) == set("6c 3c Ad 2s 8h".split())
    widget.play_hand(0)
    for index in reversed(frames):
        widget.select_frame(index)
        assert widget._frame_from_state(widget.states[widget._frame_on_screen()]) == frames[index]
        assert not widget._discard_anim
    widget.close()


def _check_draw_frames(widget, seats, draws, hero_cards, draw_steps):
    frames = {}
    hero_index = 0
    for (index, _step), (_, _, actor, action, count) in zip(draw_steps, draws, strict=True):
        widget.stateSlider.setValue(index - 1)
        widget.stateSlider.setValue(index)
        frame = widget._frame_from_state(widget.states[index])
        frames[index] = frame
        player = next(p for p in frame.players if p.name == actor)
        assert player.seat == seats[actor] and player.justacted
        assert player.discard_count == count
        assert all(not p.discard_count for p in frame.players if p.name != actor)
        if action == "discards" and count:
            assert actor in widget._discard_anim
        if actor == "Hero" and count:
            discarded, holding = hero_cards[hero_index]
            hero_index += 1
            assert player.discard_cards == ([discarded] if discarded else [])
            assert set(player.holecards) == set(holding.split())
            assert len(set(player.holecards)) == 5
        elif actor != "Hero":
            assert player.holecards == ["0x"] * 5
        widget.stateSlider.setValue(0)
        widget.select_frame(0)
        assert not widget._discard_anim
    return frames


def test_merge_missing_draw_holding_is_only_revealed_at_showdown(tmp_path, qtbot, importer, fresh_db, legacy_config):
    source = SOURCES[1][1].read_text(encoding="utf-8")
    lines = source.splitlines(keepends=True)
    lines = [line for line in lines if not ("DRAW_DRAWN_CARDS" in line and "2s,8h" in line)]
    path = tmp_path / "merge-missing-draw.txt"
    path.write_text("".join(lines), encoding="utf-8")
    importer.addImportFile(str(path), "Merge")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    ((hand_id,),) = cursor.fetchall()
    widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(widget)
    widget.play_hand(0)
    assert widget.shared_hand.drawShowdownStreet["Hero"] == 4
    index = next(i for i, step in enumerate(widget.replay_model.steps)
                 if step.kind == STEP_ACTION and step.street == "DRAWTHREE" and step.actor == "Hero"
                 and step.action == "discards")
    frame = widget._frame_from_state(widget.states[index])
    hero = next(p for p in frame.players if p.name == "Hero")
    assert set(hero.holecards) == set("6c 3c Ad 2s 2h".split())
    final = widget._frame_from_state(widget.states[-1])
    hero = next(p for p in final.players if p.name == "Hero")
    assert set(hero.holecards) == set("6c 3c Ad 2s 8h".split())
    widget.close()


@pytest.mark.parametrize(("filename", "button"), [
    ("Flop/NLHE-6max-USD-0.10-0.25-201208.player.not.in.preamble.txt", 3),
    ("Stud/7-Stud-USD-0.50-1.00-201102.Sample.txt", 8),
])
def test_merge_non_draw_button_uses_one_based_seats(filename, button):
    source = ROOT / "regression-test-files/cash/Merge" / filename
    hand = SimpleNamespace(handText=source.read_text(encoding="utf-8"), buttonpos=None)
    Merge.__new__(Merge).readButton(hand)
    assert hand.buttonpos == button
