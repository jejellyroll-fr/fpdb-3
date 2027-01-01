"""Drawn board, seat content and money stay clear of the dealer marker."""

from decimal import Decimal

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter

from fpdb_3_legacy.GuiReplayer import ReplayFrame, ReplayPlayer, build_replay_layout
from fpdb_3_legacy.replay_felt import STADIUM
from fpdb_3_legacy.replay_scene import ReplayScenePainter, SceneOptions
from fpdb_3_legacy.replayer_money import Pot, SeatMoney, TableMoney

pytestmark = [pytest.mark.qt, pytest.mark.usefixtures("qapp")]


@pytest.mark.parametrize(
    "scenario", [(560, 426, 2, 1, False), (1024, 640, 6, 1.5, True), (1280, 720, 9, 2, True), (1600, 900, 10, 1, False)]
)
@pytest.mark.parametrize("button", [0, -1])
@pytest.mark.parametrize("multiple", [False, True])
@pytest.mark.parametrize("final", [False, True])
def test_dealer_clears_drawn_content(scenario, button, multiple, final):
    width, height, count, dpr, hud = scenario
    names = [f"Player {i} long name" for i in range(count)]
    layout = build_replay_layout(
        width, height, names, names[0], "holdem", timeline=False, reserved_bottom=0, felt_shape=STADIUM, skin_felt=True
    )
    players = [
        ReplayPlayer(name, i, Decimal("12345.67"), Decimal("123.45"), "calls", False, ["As", "Kh"])
        for i, name in enumerate(names, 1)
    ]
    board = (
        {
            "FLOP1": ["2c", "4d", "9h"], "TURN1": ["Jh"], "RIVER1": ["Qs"],
            "FLOP2": ["3c", "5d", "8h"], "TURN2": ["Th"], "RIVER2": ["Ks"],
        }
        if multiple else {"FLOP": ["2c", "4d", "9h"], "TURN": ["Jh"], "RIVER": ["Qs"]}
    )
    frame = ReplayFrame("RIVER", board, set(board), Decimal("12000.50"), players, category="holdem", base="hold")
    dealer = QImage(32, 32, QImage.Format.Format_ARGB32_Premultiplied)
    dealer.fill(Qt.GlobalColor.white)
    scene = ReplayScenePainter(
        SceneOptions(
            canvas_width=width, canvas_height=height, canvas_rect=QRectF(0, 0, width, height),
            render_card_width=layout.card_width, render_card_height=layout.card_height,
            render_card_spacing=layout.card_spacing, felt_rect=layout.felt_rect,
            button_seat=players[button].seat, dealer_image=dealer, is_final_frame=final,
            hud_obstacles=[QRectF(4, 40, 90, 35)] if hud else [],
        )
    )
    image = QImage(round(width * dpr), round(height * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    money = TableMoney(
        (Pot("main", Decimal("9000")), Pot("side", Decimal("3000.50"), 1)),
        (SeatMoney(names[0], "bet", Decimal("123.45")),),
    )
    scene.paint(painter, layout, frame, money)
    painter.end()
    assert scene.chips.board.isValid()
    marker = scene.chips.dealer_rect
    assert marker is not None
    assert QRectF(0, 0, width, height).contains(marker)
    assert not marker.intersects(scene.chips.board)
    for seat in layout.seats.values():
        assert not marker.intersects(seat.panel_rect)
        assert not marker.intersects(seat.cards_rect)
    for pill in scene.chips.pills:
        assert not marker.intersects(pill.rect)
    for group, _, _ in scene.chips.groups:
        assert not marker.intersects(group)
    assert len(scene.chips.pills) >= 2
