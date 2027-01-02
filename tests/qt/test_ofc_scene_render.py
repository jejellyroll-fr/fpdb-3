"""Offscreen Qt rendering checks for OFC geometry, using invented card faces."""

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter

from fpdb_3_legacy.ofc_scene_layout import layout_ofc_scene

pytestmark = pytest.mark.qt


def qrect(rect):
    return QRectF(rect.x, rect.y, rect.width, rect.height)


def render(scene, scale):
    image = QImage(
        round(scene.viewport.width * scale),
        round(scene.viewport.height * scale),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    image.setDevicePixelRatio(scale)
    image.fill(QColor("#18212a"))
    painter = QPainter(image)
    painter.setFont(QFont("Sans Serif", 10))
    metrics = QFontMetrics(painter.font())
    for board in scene.boards:
        painter.fillRect(qrect(board.panel), QColor("#30404a"))
        label = "A very long player name with a translated seat label"
        text = metrics.elidedText(label, Qt.TextElideMode.ElideRight, int(board.name.width))
        assert metrics.horizontalAdvance(text) <= int(board.name.width)
        painter.setPen(QColor("white"))
        painter.drawText(qrect(board.name), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        for row in board.rows.values():
            for i, card in enumerate(row):
                painter.fillRect(qrect(card), QColor(("#2585cb", "#c43e49", "#30865c", "#b28b24")[i % 4]))
    if scene.tray:
        painter.fillRect(qrect(scene.tray), QColor("#344550"))
        for card in scene.pending_cards:
            painter.fillRect(qrect(card), QColor("#8395a5"))
    if scene.timeline:
        painter.fillRect(qrect(scene.timeline), QColor("#55616a"))
    painter.end()
    return image


@pytest.mark.parametrize("size", [(1600, 900), (760, 760), (640, 480)])
@pytest.mark.parametrize("scale", [1, 2])
@pytest.mark.parametrize("players,pending", [(2, 5), (3, 0), (3, 17)])
def test_offscreen_geometry_paints_every_row_and_timeline(qapp, size, scale, players, pending):
    assert qapp is not None
    scene = layout_ofc_scene(*size, players, pending_count=pending, reserved_bottom=30)
    first, second = render(scene, scale), render(scene, scale)
    assert first == second
    for board in scene.boards:
        for cards in board.rows.values():
            for card in cards:
                x = round((card.x + card.width / 2) * scale)
                y = round((card.y + card.height / 2) * scale)
                assert first.pixelColor(x, y).name() in {"#2585cb", "#c43e49", "#30865c", "#b28b24"}
    timeline = scene.timeline
    x = round((timeline.x + timeline.width / 2) * scale)
    y = round((timeline.y + timeline.height / 2) * scale)
    assert first.pixelColor(x, y).name() == "#55616a"
