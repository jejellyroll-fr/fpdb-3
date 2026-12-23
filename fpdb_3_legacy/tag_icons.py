"""The colours, the metrics and the painted icons the tag widgets draw with (#1083).

Kept out of the widgets themselves so that the compact row, the catalogue and the
picker can draw a tag the same way without importing one another, and so that no
single module has to hold the whole surface. Every colour is a role of
:class:`~fpdb_3_legacy.ThemeManager.ThemeManager`; none is written by hand.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Final

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.hand_annotation_model import TAG_ICON_GENERIC
from fpdb_3_legacy.tag_presentation import TagVisual, mark_color
from fpdb_3_legacy.ThemeManager import ThemeManager

#: Logical pixels: a compact control targets 24-32, and its icon stays smaller
#: than the text beside it, so a scaled-up text size grows the icon with it.
ICON_PX = 16
CONTROL_ICON_PX = 18
#: The chevron a compact control ends with, and the space between two of its marks.
CHEVRON_PX = 9
STRIP_GAP = 3
#: How many tags a compact control draws before it counts the rest as ``+N``.
STRIP_LIMIT = 3


def theme_colors() -> dict[str, str]:
    """The palette roles these widgets draw with; ``ThemeManager`` is the one source."""
    return ThemeManager().get_legacy_palette()


def _device_ratio() -> float:
    app = QApplication.instance()
    return float(app.devicePixelRatio()) if app is not None else 1.0


# -- the icon renderer ----------------------------------------------------


def _circle(x: float, y: float, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addEllipse(QRectF(x - radius, y - radius, radius * 2, radius * 2))
    return path


def _stroke(*points: tuple[float, float]) -> QPainterPath:
    """A straight-line path through ``points``, open unless it returns to the first one."""
    path = QPainterPath()
    path.moveTo(*points[0])
    for point in points[1:]:
        path.lineTo(*point)
    return path


def _tag_shapes() -> list[tuple[QPainterPath, bool]]:
    tag = _stroke((3.4, 3.4), (13.2, 3.4), (20.6, 10.8), (10.8, 20.6), (3.4, 13.2), (3.4, 3.4))
    return [(tag, False), (_circle(8.4, 8.4, 1.5), True)]


def _question_shapes() -> list[tuple[QPainterPath, bool]]:
    hook = QPainterPath()
    hook.moveTo(8.8, 9.4)
    hook.cubicTo(9.6, 5.8, 14.6, 5.8, 15.2, 9.2)
    hook.cubicTo(15.7, 11.7, 12, 12.1, 12, 14.4)
    return [(_circle(12, 12, 8.4), False), (_circle(12, 17, 1.4), True), (hook, False)]


def _warning_shapes() -> list[tuple[QPainterPath, bool]]:
    triangle = _stroke((12, 3.2), (21.8, 20), (2.2, 20), (12, 3.2))
    return [(triangle, False), (_stroke((12, 9), (12, 14.6)), False), (_circle(12, 17.2, 1.3), True)]


def _thumbs_up_shapes() -> list[tuple[QPainterPath, bool]]:
    wrist = QPainterPath()
    wrist.addRoundedRect(QRectF(3.4, 12.2, 5.4, 8.4), 1.6, 1.6)
    hand = QPainterPath()
    hand.moveTo(9.4, 20.6)
    hand.lineTo(17.4, 20.6)
    hand.cubicTo(19.2, 20.6, 20.2, 19.6, 20.6, 17.8)
    hand.lineTo(21.2, 14.6)
    hand.cubicTo(21.4, 13.4, 20.4, 12.4, 19.2, 12.4)
    hand.lineTo(15, 12.4)
    hand.lineTo(15, 6.6)
    hand.cubicTo(15, 4.4, 12.2, 4.2, 11.8, 6.6)
    hand.lineTo(9.4, 12.4)
    hand.closeSubpath()
    return [(wrist, False), (hand, False)]


def _book_shapes() -> list[tuple[QPainterPath, bool]]:
    left = QPainterPath()
    left.moveTo(12, 6.6)
    left.cubicTo(9.6, 4.8, 6.2, 4.6, 3.4, 5.4)
    left.lineTo(3.4, 18.6)
    left.cubicTo(6.2, 17.8, 9.6, 18, 12, 19.8)
    right = QPainterPath()
    right.moveTo(12, 6.6)
    right.cubicTo(14.4, 4.8, 17.8, 4.6, 20.6, 5.4)
    right.lineTo(20.6, 18.6)
    right.cubicTo(17.8, 17.8, 14.4, 18, 12, 19.8)
    return [(left, False), (right, False)]


def _lightning_shapes() -> list[tuple[QPainterPath, bool]]:
    bolt = _stroke((13.6, 2.6), (6.2, 13.6), (11, 13.6), (9.2, 21.4), (17.8, 9.6), (12.6, 9.6), (13.6, 2.6))
    return [(bolt, True)]


def _bubble_shapes() -> list[tuple[QPainterPath, bool]]:
    bubble = QPainterPath()
    bubble.addRoundedRect(QRectF(3.2, 3.8, 17.6, 12.2), 3, 3)
    tail = _stroke((8.4, 15.4), (7.2, 20.8), (12.6, 15.6), (8.4, 15.4))
    return [(bubble, False), (tail, True)]


#: One drawing function per semantic icon key (#1082). A key this build does not
#: know draws the generic tag rather than nothing (``HandTag.icon`` already folds
#: it, and the dict keeps the renderer total for a caller holding a bare string).
_ICON_SHAPES: Final[dict[str, Callable[[], list[tuple[QPainterPath, bool]]]]] = {
    TAG_ICON_GENERIC: _tag_shapes,
    "circle-question": _question_shapes,
    "warning": _warning_shapes,
    "thumbs-up": _thumbs_up_shapes,
    "book-open": _book_shapes,
    "lightning": _lightning_shapes,
    "speech-bubble": _bubble_shapes,
}


def _icon_shapes(icon_key: str) -> list[tuple[QPainterPath, bool]]:
    """The geometry of one semantic icon key on a 24x24 grid: ``(path, filled)``.

    These are fpdb's own shapes, drawn from a bounded key rather than loaded from
    artwork, so no emoji font, system glyph or third-party icon set is involved
    (#1082, #1083).
    """
    return _ICON_SHAPES.get(icon_key, _tag_shapes)()


def tag_pixmap(
    tag: TagVisual,
    *,
    size: int = ICON_PX,
    colors: dict[str, str] | None = None,
    ratio: float | None = None,
    grounds: Sequence[str] | None = None,
) -> QPixmap:
    """Draw one tag's icon at ``size`` logical pixels, in an accent that reads here.

    ``grounds`` are what it is drawn over; the surfaces of a pane without them.
    """
    palette = colors or theme_colors()
    ratio = _device_ratio() if ratio is None else ratio
    pixels = max(8, int(size))
    pixmap = QPixmap(int(pixels * ratio), int(pixels * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(pixels / 24.0, pixels / 24.0)
        color = QColor(
            mark_color(
                tag.color,
                grounds
                or (
                    palette.get("base", "#1b2026"),
                    palette.get("surface_panel", "#30363c"),
                    palette.get("window", "#30363c"),
                ),
                palette.get("accent", "#b64fd8"),
            )
        )
        pen = QPen(color)
        pen.setWidthF(2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        for path, filled in _icon_shapes(tag.icon):
            painter.setBrush(QColor(color) if filled else Qt.BrushStyle.NoBrush)
            painter.setPen(Qt.PenStyle.NoPen if filled else pen)
            painter.drawPath(path)
    finally:
        painter.end()
    return pixmap


def tag_icon(
    tag: TagVisual,
    *,
    size: int = ICON_PX,
    colors: dict[str, str] | None = None,
    ratio: float | None = None,
) -> QIcon:
    """The icon of one tag: its semantic shape, in its accent, readable on this theme."""
    return QIcon(tag_pixmap(tag, size=size, colors=colors, ratio=ratio))


def tag_strip_icon(
    tags: Sequence[TagVisual],
    *,
    limit: int = STRIP_LIMIT,
    colors: dict[str, str] | None = None,
    ratio: float | None = None,
) -> tuple[QIcon, QSize]:
    """What a compact control draws, and its logical size: the tags it holds, then a chevron.

    Drawn as one picture because a ``QToolButton`` given an arrow type draws the arrow
    *in place of* its icon, which left the compact control an unrecognisable chevron.
    With no tag set the generic tag icon stands for the control itself; past ``limit``
    the rest is counted as ``+N``.
    """
    palette = colors or theme_colors()
    ratio = _device_ratio() if ratio is None else ratio
    shown = list(tags[:limit]) or [TagVisual(id=0, name="")]
    hidden = len(tags) - limit
    more = f"+{hidden}" if hidden > 0 else ""
    font = QApplication.font()
    more_width = QFontMetricsF(font).horizontalAdvance(more) + STRIP_GAP if more else 0.0
    size = QSize(round(len(shown) * (ICON_PX + STRIP_GAP) + more_width + CHEVRON_PX + 1), CONTROL_ICON_PX)
    pixmap = QPixmap(size * ratio)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = 0.0
        for tag in shown:
            icon = tag_pixmap(tag, size=ICON_PX, colors=palette, ratio=ratio)
            painter.drawPixmap(QPointF(x, (size.height() - ICON_PX) / 2), icon)
            x += ICON_PX + STRIP_GAP
        pen = QPen(QColor(palette.get("text", "#eef3f7")))
        painter.setPen(pen)
        if more:
            painter.setFont(font)
            painter.drawText(QRectF(x, 0, more_width, size.height()), int(Qt.AlignmentFlag.AlignVCenter), more)
            x += more_width
        pen.setWidthF(1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        middle = size.height() / 2
        painter.drawPath(
            _stroke((x + 1, middle - 2), (x + CHEVRON_PX / 2, middle + 2), (x + CHEVRON_PX - 1, middle - 2))
        )
    finally:
        painter.end()
    return QIcon(pixmap), size
