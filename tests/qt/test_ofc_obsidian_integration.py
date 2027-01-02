"""Exercise the shared Replayer with synthetic OFC results and its real skin."""

from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.ofc_scene_layout import layout_ofc_scene
from fpdb_3_legacy.ofc_scene_painter import paint_ofc_ground
from fpdb_3_legacy.replay_skin_renderer import load_skin_renderer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
SKIN = Path(__file__).resolve().parents[2] / "gfx/replay-skins/obsidian"
SIZES = [(640, 620), (683, 680), (768, 832), (900, 620), (960, 1040), (1440, 900)]


def capture(case):
    boards = {
        "A": {"top": "As Ah Ad".split(), "middle": "2c 3c 4c 5c 6c".split(), "bottom": "7d 8d 9d Td Jd".split()},
        "B": {"top": "Ks Kh Kd".split(), "middle": "2h 3h 4h 5h 6h".split(), "bottom": "7c 8c 9c Tc Jc".split()},
    }
    data = {
        "site": "Synthetic",
        "hand_id": "42",
        "game": {"base": "ofc", "category": "ofcp"},
        "players": [{"name": n, "seat_idx": i, "starting_stack": 0} for i, n in enumerate(boards)],
        "ofc_variant": {"variant": "ofcp", "pineapple": True},
        "ofc_result": {"points_settled": {"A": 5, "B": -5}},
        "hero": "B",
    }
    if case == "G1":
        data["steps"] = [{"placed": deepcopy(boards)}]
    else:
        data["ofc_showdown_rows"] = [
            {"cards": "Qs Qc Jd".split(), "row": "top"},
            {"cards": "Qh 6s 6c 5h 5d".split(), "row": None},
        ]
    return data


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("case", ["G1", "G2"])
def test_shared_canvas_theme_round_trip(qtbot, legacy_config, size, case):
    widget = GuiReplayer(legacy_config, None, None, [capture(case)], show_window=False)
    qtbot.addWidget(widget)
    widget.resize(*size)
    widget.play_hand(0)
    widget.show()
    qtbot.wait(10)
    assert not widget.inspector.isVisible()
    skin = load_skin_renderer(SKIN)
    widget._replay_skin = lambda: None
    classic = widget.canvas.grab().toImage()
    state = deepcopy(widget.states[widget.stateSlider.value()])
    geometry = widget._ofc_scene_layout(widget.replay_model.hand, state)
    widget._replay_skin = lambda: skin
    with patch.object(skin, "_draw", wraps=skin._draw) as draw:
        obsidian = widget.canvas.grab().toImage()
        layers = {call.args[1] for call in draw.call_args_list}
    assert {"background", "table_felt", "table_frame", "player_frame"} <= layers
    assert classic != obsidian
    assert widget.states[widget.stateSlider.value()] == state
    assert widget._ofc_scene_layout(widget.replay_model.hand, state) == geometry
    widget._replay_skin = lambda: None
    assert widget.canvas.grab().toImage() == classic
    assert not widget.playPauseButton.isEnabled()
    assert not widget.stateSlider.isEnabled()
    assert not any(b.isEnabled() for b in widget.speedButtons.values())
    if case == "G1":
        assert state.visible_rows["A"]["top"] == ["As", "Ah", "Ad"]
        a, b = geometry.boards
        assert a.panel.y < b.panel.y
    else:
        assert state.unassigned_roles == ["top", None]
        assert len(state.unassigned_rows) == 2
    assert QRectF(widget.canvas.rect()).contains(widget._ofc_rect(geometry.table))


@pytest.mark.parametrize("fault", ["missing", "invalid"])
def test_missing_frame_falls_back_without_removing_felt(qapp, tmp_path, fault):
    assert qapp is not None
    import shutil

    shutil.copytree(SKIN, tmp_path / "skin")
    frame = tmp_path / "skin/table_frame.svg"
    if fault == "missing":
        frame.unlink()
    else:
        frame.write_text("<invalid")
    skin = load_skin_renderer(tmp_path / "skin")
    assert skin and skin.draws_table_felt and not skin.draws_table_frame
    image = QImage(640, 400, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    with patch.object(skin, "draw_table_felt", wraps=skin.draw_table_felt) as felt:
        paint_ofc_ground(painter, QRectF(0, 0, 640, 400), QRectF(10, 10, 620, 320), skin, "#20262b")
    painter.end()
    assert felt.called
    assert image.pixelColor(320, 11).alpha() == 255


def test_attested_hero_and_neutral_geometry():
    neutral = layout_ofc_scene(640, 468, 3, timeline=False)
    hero = layout_ofc_scene(640, 468, 3, timeline=False, hero_index=1)
    assert hero.boards[0].panel.y == hero.boards[2].panel.y < hero.boards[1].panel.y
    assert neutral.boards[0].panel.y <= neutral.boards[1].panel.y
    with pytest.raises(ValueError):
        layout_ofc_scene(640, 468, 3, hero_index=3)


@pytest.mark.parametrize("hero", [None, "A", "B", "C"])
def test_three_player_replayer_anchors_the_hero(qtbot, legacy_config, hero):
    data = capture("G1")
    data["players"].append({"name": "C", "seat_idx": 2, "starting_stack": 0})
    data["steps"][0]["placed"]["C"] = {
        "top": "Ac Kc Qc".split(),
        "middle": "2d 3d 4d 5d 6d".split(),
        "bottom": "7h 8h 9h Th Jh".split(),
    }
    data["hero"] = hero
    widget = GuiReplayer(legacy_config, None, None, [data], show_window=False)
    qtbot.addWidget(widget)
    widget.resize(1440, 900)
    widget.play_hand(0)
    widget.show()
    qtbot.wait(10)
    hand = widget.replay_model.hand
    scene = widget._ofc_scene_layout(hand, widget.states[widget.stateSlider.value()])
    bottom_index = 1 if hero is None else ["A", "B", "C"].index(hero)
    bottom = scene.boards[bottom_index].panel
    assert all(board.panel.bottom < bottom.y for i, board in enumerate(scene.boards) if i != bottom_index)
    assert hand.result.get("hero") == hero
