"""The small icon buttons the Replayer reviews a hand with, and what they draw (#977).

A favorite star, a note and a review tick, each one a 28 px button that shows its
state by its shape and not by its colour alone: the star is filled or hollow, the page
is ruled or blank, the tick stands in a full or an empty disc. The shapes are the ones
the Hand Viewer's Annotations column draws (#976), so a hand looks the same in both.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QKeyEvent, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QSizePolicy, QToolButton, QWidget

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.annotation_cell import FAVORITE_COLOR, REVIEWED_COLOR, note_paths, star_path
from fpdb_3_legacy.tag_icons import CONTROL_ICON_PX, theme_colors
from fpdb_3_legacy.tag_picker import takes_activation_key

FAVORITE: Final = "favorite"
NOTE: Final = "note"
REVIEWED: Final = "reviewed"
WARNING: Final = "warning"

#: Logical pixels, between the 24 and 32 a compact control targets.
BUTTON_PX: Final = 28
#: An unsaved note and a failure use the same accent: both ask to be looked at.
ATTENTION_COLOR: Final = "#e07b26"


def _tick() -> QPainterPath:
    path = QPainterPath(QPointF(7.6, 12.4))
    path.lineTo(10.8, 15.6)
    path.lineTo(16.6, 8.8)
    return path


def _disc() -> QPainterPath:
    path = QPainterPath()
    path.addEllipse(QRectF(3.2, 3.2, 17.6, 17.6))
    return path


def _warning() -> QPainterPath:
    """A triangle holding an exclamation mark."""
    path = QPainterPath(QPointF(12, 3.6))
    path.lineTo(21.2, 19.8)
    path.lineTo(2.8, 19.8)
    path.closeSubpath()
    path.moveTo(12, 9.6)
    path.lineTo(12, 13.6)
    path.moveTo(12, 16.6)
    path.lineTo(12, 16.8)
    return path


def mark_icon(kind: str, *, active: bool = False, attention: bool = False, size: int = CONTROL_ICON_PX) -> QIcon:
    """Draw one mark in its state, in colours that read on the theme's panel.

    ``active`` is what the mark stands for being set; ``attention`` adds a dot in the
    corner, for a note that is typed and not saved.
    """
    palette = theme_colors()
    surfaces = (palette.get("surface_panel", "#30363c"), palette.get("window", "#30363c"))

    def readable(color: str) -> QColor:
        return QColor(color_contrast.readable_on(color, surfaces, color_contrast.GRAPHIC_MIN))

    muted = readable(palette.get("muted_text", "#aab4be"))
    app = QApplication.instance()
    ratio = float(app.devicePixelRatio()) if isinstance(app, QApplication) else 1.0
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)

    def draw(path: QPainterPath, color: QColor, *, fill: bool = False, width: float = 2.0) -> None:
        painter.setBrush(color if fill else Qt.BrushStyle.NoBrush)
        pen = QPen(color, width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(path)

    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(size / 24.0, size / 24.0)
        if kind == FAVORITE:
            draw(star_path(), readable(FAVORITE_COLOR) if active else muted, fill=active, width=1.6)
        elif kind == NOTE:
            color = readable(palette.get("text", "#eef3f7")) if active else muted
            for path, _filled in note_paths()[: None if active else 1]:  # the page alone, or ruled
                draw(path, color, width=1.8)
        elif kind == REVIEWED:
            draw(_disc(), readable(REVIEWED_COLOR) if active else muted, fill=active, width=1.8)
            draw(_tick(), QColor(surfaces[0]) if active else muted, width=2.2)
        else:
            draw(_warning(), readable(ATTENTION_COLOR))
        if attention:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(readable(ATTENTION_COLOR))
            painter.drawEllipse(QPointF(19.2, 4.8), 4.2, 4.2)
    finally:
        painter.end()
    return QIcon(pixmap)


class MarkButton(QToolButton):
    """One mark as a button: an icon that shows the state, words that say it.

    Reached with Tab and never by a click, so the Replayer's keys keep working after
    the mouse used one; once it has the keyboard, Space and Return press it.
    """

    def __init__(self, kind: str, parent: QWidget | None = None, *, checkable: bool = False) -> None:
        super().__init__(parent)
        self.kind = kind
        self._active = False
        self._attention = False
        self.setObjectName("reviewMark")
        self.setCheckable(checkable)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedSize(BUTTON_PX, BUTTON_PX)
        if checkable:
            self.toggled.connect(lambda checked: self.show_state(active=checked))
        self.redraw()

    def show_state(self, *, active: bool, attention: bool = False) -> None:
        """Draw the mark set or not, with or without the dot that asks for a look."""
        self._active, self._attention = active, attention
        self.redraw()

    def redraw(self) -> None:
        """Draw the icon again, in the colours of the theme in use now."""
        self.setIcon(mark_icon(self.kind, active=self._active, attention=self._attention))

    def describe(self, name: str, detail: str) -> None:
        """Name the button, and say its state or what it does in its tooltip."""
        self.setAccessibleName(name)
        self.setAccessibleDescription(detail)
        self.setToolTip(detail)

    def event(self, event: QEvent) -> bool:  # Qt override
        """Keep the keys that press the button while it has the keyboard."""
        if takes_activation_key(event):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Return presses the button as Space does."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)


__all__ = ["BUTTON_PX", "FAVORITE", "NOTE", "REVIEWED", "WARNING", "MarkButton", "mark_icon"]
