"""Inspectable session candles with stable positions for missing quotes."""

# Qt overrides and signals retain their Qt names.
# pylint: disable=invalid-name

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from fpdb_3_legacy.color_contrast import GRAPHIC_MIN, readable_on
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_number
from fpdb_3_legacy.research_longitudinal_series import SessionQuote
from fpdb_3_legacy.ring_stats.styles import get_theme_palette


@dataclass(frozen=True)
class CandleGeometry:
    number: int
    slot: QRectF
    body: QRectF | None
    wick_top: float | None
    wick_bottom: float | None
    rising: bool
    flat: bool


class QuotesChartWidget(QWidget):
    """Paint and inspect session quotes using the same geometry for hit testing."""

    sessionSelected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._quotes: tuple[SessionQuote, ...] = ()
        self._selected: int | None = None
        self.setMinimumHeight(220)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(_("Session candles in big blinds"))
        self.setAccessibleDescription(_("Use the left and right arrow keys to inspect sessions."))

    def set_quotes(self, quotes: Sequence[SessionQuote]) -> None:
        self._quotes = tuple(quotes)
        self._selected = None
        self.update()

    def clear(self) -> None:
        self.set_quotes(())

    def select_session(self, number: int | None) -> None:
        if number != self._selected and any(quote.number == number for quote in self._quotes):
            self._selected = number
            self.update()
            self.sessionSelected.emit(number)

    def _plot_rect(self) -> QRectF:
        return QRectF(52, 18, max(1, self.width() - 66), max(1, self.height() - 48))

    def _value_range(self) -> tuple[float, float]:
        values = [0.0]
        for quote in self._quotes:
            values.extend(v for v in (quote.open_bb, quote.high_bb, quote.low_bb, quote.close_bb) if v is not None)
        low, high = min(values), max(values)
        return (low, high + 1) if low == high else (low, high)

    def candle_geometry(self) -> list[CandleGeometry]:
        """Return every ordinal, including slots with unavailable quotes."""
        if not self._quotes:
            return []
        rect = self._plot_rect()
        low, high = self._value_range()
        width = rect.width() / len(self._quotes)

        def y(value):
            return rect.bottom() - (value - low) / (high - low) * rect.height()

        geometry = []
        for index, quote in enumerate(self._quotes):
            slot = QRectF(rect.left() + index * width, rect.top(), width, rect.height())
            body = top = bottom = None
            rising = flat = False
            if quote.open_bb is not None and quote.close_bb is not None:
                rising, flat = quote.close_bb > quote.open_bb, quote.close_bb == quote.open_bb
                upper, lower = y(max(quote.open_bb, quote.close_bb)), y(min(quote.open_bb, quote.close_bb))
                body = QRectF(slot.left() + width * .2, upper, width * .6, max(1, lower - upper))
                top = y(quote.high_bb) if quote.high_bb is not None else None
                bottom = y(quote.low_bb) if quote.low_bb is not None else None
            geometry.append(CandleGeometry(quote.number, slot, body, top, bottom, rising, flat))
        return geometry

    def session_at(self, position: QPointF) -> int | None:
        """Resolve a pointer using the current painted slots, including gaps."""
        return next((c.number for c in self.candle_geometry() if c.slot.contains(position)), None)

    def mouseMoveEvent(self, event):  # noqa: N802  # Qt override
        self.select_session(self.session_at(event.position()))

    def mousePressEvent(self, event):  # noqa: N802  # Qt override
        self.setFocus()
        self.select_session(self.session_at(event.position()))

    def focusInEvent(self, event):  # noqa: N802  # Qt override
        super().focusInEvent(event)
        if self._selected is None and self._quotes:
            self.select_session(self._quotes[0].number)

    def keyPressEvent(self, event):  # noqa: N802  # Qt override
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self._quotes:
            numbers = [quote.number for quote in self._quotes]
            index = numbers.index(self._selected) if self._selected in numbers else 0
            step = -1 if event.key() == Qt.Key.Key_Left else 1
            self.select_session(numbers[min(len(numbers) - 1, max(0, index + step))])
            event.accept()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event):  # noqa: N802  # Qt override
        painter = QPainter(self)
        palette = get_theme_palette()
        ground = palette["base"]
        painter.fillRect(self.rect(), QColor(ground))
        ink = QColor(readable_on(palette["text"], ground))
        accent = QColor(readable_on(palette["accent"], ground, GRAPHIC_MIN))
        painter.setPen(ink)
        if not self._quotes:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, _("No session quotes in this window"))
            painter.end()
            return
        rect = self._plot_rect()
        low, high = self._value_range()
        painter.drawText(QPointF(3, rect.top() + 10), format_number(high, 1))
        painter.drawText(QPointF(3, rect.bottom()), format_number(low, 1))
        for candle in self.candle_geometry():
            if candle.number == self._selected:
                painter.setPen(QPen(accent, 2))
                painter.drawLine(candle.slot.topLeft(), candle.slot.bottomLeft())
            painter.setPen(QPen(ink, 1.5))
            if candle.body is None:
                painter.drawText(candle.slot, Qt.AlignmentFlag.AlignCenter, "×")
                continue
            center = candle.body.center().x()
            if candle.wick_top is not None:
                painter.drawLine(QPointF(center, candle.wick_top), QPointF(center, candle.body.top()))
            if candle.wick_bottom is not None:
                painter.drawLine(QPointF(center, candle.body.bottom()), QPointF(center, candle.wick_bottom))
            painter.setBrush(ink if not candle.rising and not candle.flat else Qt.BrushStyle.NoBrush)
            painter.drawRect(candle.body)
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.end()
