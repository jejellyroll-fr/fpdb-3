"""One real table of the certification, rendered with the painter the replayer uses (#1116)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QRectF

from fpdb_3_legacy.replay_down_cards import DOWN_CARD_DROP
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


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[workspace.Hands]:
    for name in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME", "APPDATA", "FPDB_REPLAY_SKIN"):
        monkeypatch.setenv(name, "")  # isolate() changes them for the process: this puts them back afterwards
    workspace.isolate(tmp_path)
    workspace.build(tmp_path, demo_hands=1)
    opened = workspace.Hands(tmp_path)
    yield opened
    opened.close()


@pytest.mark.usefixtures("qapp")
def test_the_cards_are_measured_where_they_are_drawn(store: workspace.Hands) -> None:
    def cards(name: str, step: str) -> tuple[dict[str, QRectF], Any, int]:
        scenario = hands.SCENARIOS[name]
        scene = scenes.render(store.load(scenario), scenario, step, skins.Look(skins.BUILTIN), scenes.View()).scene
        return scene.card_areas, scene.layout.seats, scene.options.render_card_height

    # A board run twice draws its winners by a path of its own, their winning cards lifted.
    areas, seats, height = cards("run-it-twice-6max", hands.END)
    assert set(areas) >= {"alice", "bob"}
    assert max(area.height() for area in areas.values()) > height * 1.1

    # A stud hand sets its face-down cards lower than the others.
    areas, seats, height = cards("stud8-8max", hands.LAST_ACTION)
    drop = int(height * DOWN_CARD_DROP)
    assert areas["alice"].bottom() == pytest.approx(seats["alice"].cards_rect.y() + height + drop, abs=1.5)
