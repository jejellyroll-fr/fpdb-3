"""On a French screen, the replayer and the hand viewers read French over English keys (#1116)."""

# pylint: disable=protected-access,redefined-outer-name  # the widgets' own parts; pytest fixtures

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter

from fpdb_3_legacy import i18n_compile, replay_scene
from tests.qt.test_replayer_bb_amounts import import_hand, replay
from tests.qt.test_table_columns_and_export import _user_moves

pytest_plugins = ("tests.qt.test_replayer_bb_amounts", "tests.qt.test_table_columns_and_export")

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

FRENCH = Path(__file__).resolve().parents[2] / "locale" / "fpdb-fr_FR.po"


@pytest.fixture(autouse=True)
def _french(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The French catalogue behind the builtin ``_``, put back after the test."""
    messages = i18n_compile.parse_po(FRENCH)
    monkeypatch.setattr("builtins._", lambda text: messages.get(text, text), raising=False)
    yield


@pytest.fixture
def replayer(qtbot, config, importer, fresh_db, tmp_path) -> Any:  # noqa: F811
    return replay(qtbot, config, fresh_db, import_hand(importer, fresh_db, tmp_path, "holdem/cash_nl_6max.txt"))


def _step(replayer: Any, accepts: Callable[[Any], bool]) -> int:
    """The first step whose last action is accepted."""
    return next(
        index
        for index, state in enumerate(replayer.states)
        if any(player.justacted and accepts(player) for player in state.players.values())
    )


class _Words:
    """A painter proxy that keeps the words it draws."""

    def __init__(self, image: QImage) -> None:
        self._painter = QPainter(image)
        self.words: list[str] = []

    def __getattr__(self, name: str) -> Any:
        if name == "drawText":
            return self.draw_text
        return getattr(self._painter, name)

    def draw_text(self, *args: Any) -> Any:
        self.words += [arg for arg in args if isinstance(arg, str)]
        return self._painter.drawText(*args)

    def end(self) -> None:
        self._painter.end()


def _seat_words(replayer: Any, index: int) -> list[str]:
    """What the scene writes on the table at one step."""
    replayer.stateSlider.setValue(index)
    kept: list[str] = []
    paint = replay_scene.ReplayScenePainter.paint

    def recorded(scene: Any, _painter: QPainter, *args: Any) -> None:
        image = QImage(replayer.canvas.size(), QImage.Format.Format_RGB32)
        words = _Words(image)
        try:
            paint(scene, words, *args)
        finally:
            words.end()
        kept.extend(words.words)

    with patch.object(replay_scene.ReplayScenePainter, "paint", recorded):
        replayer.canvas.grab()
    return kept


def test_the_seats_are_drawn_in_french(replayer) -> None:
    words = _seat_words(replayer, _step(replayer, lambda player: player.action == "raises"))

    assert "relance" in words
    assert "grosse blinde" in words
    assert any(word.startswith("PRÉFLOP") or "·  PRÉFLOP" in word for word in words)
    assert not {"raises", "folds", "big blind", "small blind"} & set(words)

    collected = _seat_words(replayer, len(replayer.states) - 1)
    assert any(word.startswith("gagne ") for word in collected)
    assert not any("collected" in word for word in collected)


def test_the_states_keep_the_english_action_keys(replayer) -> None:
    actions = {player.action for state in replayer.states for player in state.players.values()}

    assert {"big blind", "raises", "folds", "collected"} <= actions


def test_the_street_buttons_are_french_and_keyed_in_english(replayer) -> None:
    assert list(replayer.streetButtons) == ["PREFLOP", "FLOP", "TURN", "RIVER"]
    assert replayer.streetButtons["PREFLOP"].text() == "Préflop"

    replayer.streetButtons["FLOP"].click()
    assert replayer.states[replayer.stateSlider.value()].street == "FLOP"


def test_the_inspector_names_the_street_and_the_action_in_french(replayer) -> None:
    index = _step(replayer, lambda player: player.action == "raises")
    replayer.stateSlider.setValue(index)

    assert replayer._step_label().startswith("Préflop · action ")
    assert " relance " in replayer._current_action_summary(replayer._frame_from_state(replayer.states[index]))
    rows = replayer._inspector_timeline()
    assert rows[-1].action == "raises"
    assert " : relance à " in rows[-1].text or " : relance [" in rows[-1].text


def test_the_play_button_stays_french_after_a_pause(replayer) -> None:
    words = []
    for _press in range(2):
        replayer.play_clicked(True)
        words.append(replayer.playPauseButton.text())

    assert words == ["Pause", "Lecture"]


def _headers(viewer: Any) -> list[str]:
    return [viewer.model.headerData(column, Qt.Orientation.Horizontal) for column in range(viewer.model.columnCount())]


@pytest.mark.parametrize("name", ["cash_viewer", "tourney_viewer"])
def test_the_viewer_columns_are_french_and_stored_by_english_keys(name: str, request, layouts) -> None:  # noqa: F811
    viewer = request.getfixturevalue(name)
    headers = _headers(viewer)

    assert headers[viewer.colnum["Street0"]] == "Mains"
    assert headers[viewer.colnum["Action0"]] == "Action préflop"
    assert headers[viewer.colnum["Total Pot"]] == "Pot total"
    assert headers[viewer.colnum["Won"]] == "Gagné"
    # The limit played and the money put in: two different words side by side.
    assert (headers[viewer.colnum["Stakes"]], headers[viewer.colnum["Bet"]]) == ("Limites", "Mise")
    assert viewer._columns.keys() == list(viewer.colnum)

    _user_moves(viewer.view, viewer.colnum["Net"], 0)
    viewer._columns.save()
    ((_table_name, _layout),) = layouts.saved.items()
    saved = layouts.get_table_layout(_table_name)
    assert saved["order"][0] == "Net"
    assert set(saved["order"]) == set(viewer.colnum)
