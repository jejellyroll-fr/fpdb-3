"""The shared scene painter renders a prepared frame to a caller-owned QImage (#1112, #1115).

The hand-replay drawing lives in ``ReplayScenePainter``: it takes a caller-owned
``QPainter`` plus a prepared layout, frame, money and :class:`SceneOptions`, and reads
no widget, slider, database or timer.  That separation is what lets #1115 render
deterministic offscreen frames.  These tests render a real hand's frame to a ``QImage``
through the scene painter alone -- no widget paint device -- and check the result is
non-empty and byte-for-byte deterministic for a fixed set of prepared inputs.

The desktop path is proved separately: the before/after canvas captures for this
refactor are pixel-identical (see the PR), so the widget still paints exactly what it
did before the extraction.
"""

# pylint: disable=protected-access,redefined-outer-name  # pytest fixtures and the replayer's preparation hooks

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter

from fpdb_3_legacy.GuiReplayer import GuiReplayer, order_players_clockwise, table_money
from fpdb_3_legacy.replay_scene import ReplayScenePainter

pytestmark = pytest.mark.qt

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars" / "holdem"


@pytest.fixture
def config(legacy_config, monkeypatch):
    """The test configuration, with saving recorded instead of written over HUD_config.xml."""
    monkeypatch.setattr(legacy_config, "save", lambda *args, **kwargs: None)
    return legacy_config


def _replayer(qtbot, config, importer, fresh_db, tmp_path, name: str) -> GuiReplayer:
    copy = tmp_path / name
    copy.write_bytes((FIXTURES / name).read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    replayer = GuiReplayer(config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.show()
    replayer.play_hand(0)
    return replayer


def _prepare(replayer: GuiReplayer):
    """Build the scene inputs exactly as ``GuiReplayer.paint_canvas`` does, once.

    Returns ``(options, layout, frame, money, width, height)``.  Preparing once and
    reusing the bundle freezes every input the scene reads -- including the fold and
    discard animation clocks -- so a fixed bundle must render identically every time.
    """
    index = replayer._frame_on_screen()
    state = replayer.states[index]
    frame = replayer._frame_from_state(state)
    frame.players = order_players_clockwise(frame.players, replayer.Heroes)
    layout = replayer._canvas_layout(frame)
    is_final_frame = replayer._is_final_frame(index)
    money = table_money(state)
    options = replayer._scene_options(layout, index, frame, is_final_frame)
    return options, layout, frame, money, replayer.canvas.width(), replayer.canvas.height()


def _render(prepared) -> QImage:
    """Render a prepared bundle to a caller-owned QImage -- the #1115 image target."""
    options, layout, frame, money, width, height = prepared
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    ReplayScenePainter(options).paint(painter, layout, frame, money)
    painter.end()
    return image


def _pixels(image: QImage) -> np.ndarray:
    """The image as an RGBA array in the premultiplied format the target uses."""
    converted = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    width, height = converted.width(), converted.height()
    arr = np.frombuffer(bytes(converted.constBits()), dtype=np.uint8)
    arr = arr.reshape(height, converted.bytesPerLine())[:, : width * 4]
    return arr.reshape(height, width, 4)


def test_scene_painter_renders_a_frame_to_an_offscreen_image(qtbot, config, importer, fresh_db, tmp_path) -> None:
    replayer = _replayer(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    replayer.resize(1280, 800)
    last = replayer._frame_count() - 1
    replayer.select_frame(last)  # showdown: hole cards and chips are on the felt
    qtbot.waitUntil(lambda: replayer._frame_on_screen() == last)

    prepared = _prepare(replayer)
    image = _render(prepared)

    assert image.width() == replayer.canvas.width()
    assert image.height() == replayer.canvas.height()
    # Non-empty: the scene painted the felt, the board, the seats and the chips.
    assert int((_pixels(image)[:, :, 3] > 0).sum()) > 0


def test_scene_render_is_deterministic_for_fixed_inputs(qtbot, config, importer, fresh_db, tmp_path) -> None:
    replayer = _replayer(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    replayer.resize(1280, 800)
    last = replayer._frame_count() - 1
    replayer.select_frame(last)
    qtbot.waitUntil(lambda: replayer._frame_on_screen() == last)

    prepared = _prepare(replayer)
    first = _render(prepared)
    second = _render(prepared)
    # Same prepared inputs -> byte-identical frames: the scene holds no hidden clock,
    # randomness or widget state, which is what #1115's offscreen frames require.
    assert np.array_equal(_pixels(first), _pixels(second))
