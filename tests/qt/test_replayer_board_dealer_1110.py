"""Actual board extents and dealer placement on dense replay canvases."""

from decimal import Decimal

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter

from fpdb_3_legacy.GuiReplayer import ReplayFrame, ReplayPlayer, build_replay_layout
from fpdb_3_legacy.replay_felt import STADIUM
from fpdb_3_legacy.replay_scene import ReplayScenePainter, SceneOptions
from fpdb_3_legacy.replayer_money import TableMoney

pytestmark = [pytest.mark.qt, pytest.mark.usefixtures("qapp")]


@pytest.mark.parametrize("size", [(560, 426), (1024, 640), (1600, 900)])
@pytest.mark.parametrize("button", [1, 4, 8])
@pytest.mark.parametrize("multiple", [False, True])
def test_dealer_clears_the_drawn_board_rows(size, button, multiple):
    names = [f"player{i}" for i in range(10)]
    width, height = size
    layout = build_replay_layout(
        width, height, names, names[0], "holdem", timeline=False, reserved_bottom=0, felt_shape=STADIUM, skin_felt=True
    )
    players = [ReplayPlayer(name, i, Decimal(100), Decimal(0), None, False, []) for i, name in enumerate(names, 1)]
    board = (
        {
            "FLOP1": ["2c", "4d", "9h"],
            "TURN1": ["Jh"],
            "RIVER1": ["Qs"],
            "FLOP2": ["3c", "5d", "8h"],
            "TURN2": ["Th"],
            "RIVER2": ["Ks"],
        }
        if multiple
        else {"FLOP": ["2c", "4d", "9h"], "TURN": ["Jh"], "RIVER": ["Qs"]}
    )
    frame = ReplayFrame("RIVER", board, set(board), Decimal(0), players, category="holdem", base="hold")
    dealer = QImage(32, 32, QImage.Format.Format_ARGB32_Premultiplied)
    dealer.fill(Qt.GlobalColor.white)
    scene = ReplayScenePainter(
        SceneOptions(
            canvas_width=width,
            canvas_height=height,
            canvas_rect=QRectF(0, 0, width, height),
            render_card_width=layout.card_width,
            render_card_height=layout.card_height,
            render_card_spacing=layout.card_spacing,
            felt_rect=layout.felt_rect,
            button_seat=button,
            dealer_image=dealer,
        )
    )
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    scene.paint(painter, layout, frame, TableMoney())
    painter.end()
    assert scene.chips.board.isValid()
    assert scene.chips.dealer_rect is not None
    assert not scene.chips.dealer_rect.intersects(scene.chips.board)
