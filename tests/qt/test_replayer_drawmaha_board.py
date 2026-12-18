"""The replayer paints Drawmaha's board on the draw round that deals it (#1157).

Drawmaha is a draw game that also deals a flop, a turn and a river, one on each
of its three rounds. This drives a real offscreen replayer on the KingsClub
Drawmaha hand of the corpus, read back from the database as the window reads it,
and checks the board reaches the canvas:

* the rebuilt hand carries the flop, turn and river in its board;
* each draw round renders the board street it deals, with the cards the history
  printed, and nothing before the first one;
* the painted canvas really draws them: dropping those board streets from the
  frame leaves a different picture.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QBuffer, QIODevice

from fpdb_3_legacy.GuiReplayer import GuiReplayer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "regression-test-files"
    / "cash"
    / "KingsClub"
    / "Draw"
    / "2-7 Drawmaha-FL-USD-60-120-202108.showdown.txt"
)
BOARD_STREETS = ("FLOP", "TURN", "RIVER")
# The board the history prints, street by street.
DEALT = {"FLOP": ["3c", "5c", "7s"], "TURN": ["Kc"], "RIVER": ["Jd"]}


def _canvas_png(replayer) -> bytes:
    """The canvas exactly as it paints now, as PNG bytes."""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    replayer.canvas.grab().toImage().save(buffer, "PNG")
    pixels = bytes(buffer.data())
    buffer.close()
    return pixels


@pytest.fixture
def drawmaha_replayer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    copy = tmp_path / FIXTURE.name
    copy.write_bytes(FIXTURE.read_bytes())
    importer.addImportFile(str(copy), "KingsClub")
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT MAX(id) FROM Hands")
    entries = [int(cursor.fetchone()[0])]

    widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), entries, db=fresh_db)
    qtbot.addWidget(widget)
    widget.play_hand(0)
    yield widget
    widget.close()


def _rendered_board(replayer) -> list[tuple[int, dict[str, list[str]]]]:
    """Every frame, with the board streets it renders and the cards they hold."""
    shown = []
    for index, state in enumerate(replayer.states):
        frame = replayer._frame_from_state(state)
        shown.append(
            (
                index,
                {
                    street: list(frame.board.get(street) or [])
                    for street in BOARD_STREETS
                    if street in frame.render_board
                },
            )
        )
    return shown


def test_the_rebuilt_hand_carries_the_drawmaha_board(drawmaha_replayer) -> None:
    hand = drawmaha_replayer.replay_model.hand

    assert hand.gametype["category"] == "drawmaha"
    assert {street: list(hand.board.get(street) or []) for street in BOARD_STREETS} == DEALT


def test_each_draw_round_renders_the_board_street_it_deals(drawmaha_replayer) -> None:
    frames = _rendered_board(drawmaha_replayer)

    firsts: dict[str, int] = {}
    for index, rendered in frames:
        for street, cards in rendered.items():
            firsts.setdefault(street, index)
            assert cards == DEALT[street], (index, street, cards)

    assert set(firsts) == set(BOARD_STREETS)
    assert firsts["FLOP"] < firsts["TURN"] < firsts["RIVER"]
    # Nothing of the board is on screen before its flop is dealt.
    assert all(not rendered for index, rendered in frames if index < firsts["FLOP"])


def test_the_canvas_draws_the_board_streets_of_the_frame(drawmaha_replayer) -> None:
    last = len(drawmaha_replayer.states) - 1
    drawmaha_replayer.select_frame(last)
    with_board = _canvas_png(drawmaha_replayer)

    drawmaha_replayer.states[last].renderBoard -= set(BOARD_STREETS)
    drawmaha_replayer.select_frame(last)
    without_board = _canvas_png(drawmaha_replayer)

    assert with_board != without_board
