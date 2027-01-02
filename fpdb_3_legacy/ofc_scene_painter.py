"""OFC background and seat layers using the shared replayer skin renderer."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPen


def _draw_layer(draw, painter, rect, **kwargs):
    try:
        return bool(draw(painter, rect, **kwargs))
    except (OSError, RuntimeError, ValueError):
        return False


def paint_ofc_ground(painter, canvas, table, skin, background):
    painter.fillRect(canvas, QColor(background))
    if skin is not None:
        _draw_layer(skin.draw_background, painter, canvas)
    if skin is None or not _draw_layer(skin.draw_table_felt, painter, table):
        gradient = QLinearGradient(table.topLeft(), table.bottomRight())
        gradient.setColorAt(0, QColor("#34424a"))
        gradient.setColorAt(1, QColor("#172126"))
        painter.setBrush(gradient)
        painter.setPen(QPen(QColor("#65737d"), 2))
        painter.drawEllipse(table)
    if skin is None or not _draw_layer(skin.draw_table_frame, painter, table):
        painter.setPen(QPen(QColor("#85929a"), 3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(table.adjusted(1, 1, -1, -1))


def paint_ofc_seat_frame(painter, heading, skin, *, active=False):
    """Return the area available for the seat label, preserving artwork proportions."""
    if skin is not None:
        # Leave room for the player name and the hero marker.
        width = min(heading.width(), max(110.0, heading.height() * 240 / 88))
        frame = QRectF(heading.center().x() - width / 2, heading.y(), width, heading.height())
        if _draw_layer(skin.draw_player_frame, painter, frame, active=active):
            return frame.adjusted(6, 1, -6, -1)
    painter.setPen(QPen(QColor("#78b7ff" if active else "#40505b"), 1))
    painter.setBrush(QColor("#202c32"))
    painter.drawRoundedRect(heading, 4, 4)
    return heading.adjusted(2, 0, -2, 0)
