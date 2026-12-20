"""One real table of the certification, rendered with the painter the replayer uses (#1116)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.replayer_certification import hands, scenes, skins, workspace

pytestmark = pytest.mark.qt


@pytest.mark.usefixtures("qapp")
def test_two_renders_agree_and_a_skin_moves_only_what_it_declares(tmp_path: Path) -> None:
    scenario = hands.SCENARIOS["double-board-6max"]
    hand, view = hands.double_board_bomb_pot(), scenes.View(1280, 800)
    plain = skins.Look(skins.BUILTIN)
    synthetic = skins.synthetic(tmp_path)

    first = scenes.render(hand, scenario, hands.END, plain, view)
    again = scenes.render(hand, scenario, hands.END, plain, view)
    other = scenes.render(hand, scenario, hands.END, synthetic, view)

    assert first.pixels == again.pixels
    assert first.pixels != other.pixels
    assert first.geometry != other.geometry  # an ellipse, then a stadium
    assert len(first.scene.board_areas) == 2
    assert not [problem for problem in first.problems if problem["check"] in {"board missing", "hidden card shown"}]


@pytest.mark.usefixtures("qapp")
def test_run_it_twice_records_winning_hole_cards(tmp_path: Path) -> None:
    scenario = hands.SCENARIOS["run-it-twice-6max"]
    workspace.isolate(tmp_path)
    workspace.build(tmp_path, demo_hands=1)
    store = workspace.Hands(tmp_path)
    try:
        assert store.config.general.get("replayer_skin") == ""
        shot = scenes.render(store.load(scenario), scenario, hands.END, skins.Look(skins.BUILTIN), scenes.View())
    finally:
        store.close()

    assert set(shot.scene.card_areas) >= {"alice", "bob"}
