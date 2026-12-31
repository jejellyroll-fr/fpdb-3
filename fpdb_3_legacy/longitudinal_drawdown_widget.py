"""Display chronological drawdown and its exact endpoints."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QLabel, QVBoxLayout, QWidget

from fpdb_3_legacy.color_contrast import GRAPHIC_MIN, readable_on
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_datetime, format_number
from fpdb_3_legacy.longitudinal_drawdown import DrawdownPoint, DrawdownTrace
from fpdb_3_legacy.ring_stats.styles import get_theme_palette


def point_description(point: DrawdownPoint | None) -> str:
    if point is None:
        return _("Unavailable")
    if point.ordinal == 0:
        return _("Start · 0 bb")
    date = format_datetime(point.at) + " UTC" if point.at else _("Unknown date")
    value = format_number(point.cumulative_bb, 2, show_plus=True) if point.cumulative_bb is not None else _("Unavailable")
    hand = _("Hand")
    return f"{hand} {point.ordinal} · {date} · {value} bb"


class DrawdownPlot(QWidget):
    """Plot drawdown below zero using the trace's chronological ordinals."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.trace: DrawdownTrace | None = None
        self.setMinimumHeight(155)
        self.setAccessibleName(_("Drawdown by hand in big blinds"))

    def set_trace(self, trace: DrawdownTrace | None) -> None:
        self.trace = trace
        self.update()

    def paintEvent(self, _event):  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        if self.trace is None or self.trace.magnitude_bb is None:
            return
        trace = self.trace
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = get_theme_palette()
        ground = palette["base"]
        painter.fillRect(self.rect(), QColor(ground))
        ink = QColor(readable_on(palette["text"], ground))
        accent = QColor(readable_on(palette["accent"], ground, GRAPHIC_MIN))
        rect = QRectF(70, 18, max(1, self.width() - 88), max(1, self.height() - 45))
        depth = max(trace.magnitude_bb, 1e-9) if trace.magnitude_bb else 1.0
        last = max(point.ordinal for point in trace.points)

        def position(point: DrawdownPoint) -> QPointF:
            return QPointF(rect.left() + point.ordinal / max(1, last) * rect.width(),
                           rect.top() - (point.drawdown_bb or 0) / depth * rect.height())

        painter.setPen(QPen(ink, 1, Qt.PenStyle.DotLine))
        painter.drawLine(rect.topLeft(), rect.topRight())
        painter.drawText(QPointF(3, rect.top() + 4), "0 bb")
        painter.drawText(QPointF(3, rect.bottom()), format_number(-depth, 1))
        painter.drawText(QPointF(rect.left(), self.height() - 5), "0")
        painter.drawText(QPointF(rect.right() - 35, self.height() - 5), str(last))
        painter.setPen(QPen(ink, 2))
        previous = None
        for point in trace.points:
            if point.drawdown_bb is None:
                previous = None
                continue
            current = position(point)
            if previous is not None:
                painter.drawLine(previous, current)
            previous = current
        for marker in (trace.peak, trace.trough, trace.recovery):
            if marker is not None:
                painter.setPen(QPen(accent, 2))
                painter.drawEllipse(position(marker), 4, 4)
        painter.end()


class DrawdownWidget(QWidget):
    """Select a period and read the full-resolution peak and trough."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.traces: dict[str, DrawdownTrace | None] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.period = QComboBox()
        self.period.setAccessibleName(_("Drawdown period"))
        self.period.addItems(["A", "B"])
        layout.addWidget(self.period)
        self.plot = DrawdownPlot()
        layout.addWidget(self.plot)
        self.details = QLabel("")
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.details)
        self.period.currentTextChanged.connect(self._render)
        self.hide()

    def clear_comparison(self) -> None:
        self.traces.clear()
        self.plot.set_trace(None)
        self.details.clear()
        self.hide()

    def set_traces(self, before: DrawdownTrace | None, after: DrawdownTrace | None) -> None:
        self.traces = {"A": before, "B": after}
        self._render()
        self.show()

    def _render(self, *_args) -> None:
        trace = self.traces.get(self.period.currentText())
        self.plot.set_trace(trace)
        if trace is None or trace.magnitude_bb is None:
            self.details.setText(_("Drawdown unavailable. No hands have a usable big blind."))
            return
        magnitude = format_number(trace.magnitude_bb, 2)
        recovery = point_description(trace.recovery) if trace.recovery else _("Not recovered in this period")
        if trace.magnitude_bb == 0:
            recovery = _("No decline recorded")
        duration = ""
        if trace.peak is not None and trace.trough is not None:
            duration_label = _("hands from peak to trough")
            duration = f" · {trace.trough.ordinal - trace.peak.ordinal} {duration_label}"
        maximum, peak, trough, recovery_label = _("Maximum drawdown"), _("Peak"), _("Trough"), _("Recovery")
        bucket, hands, excluded = _("Deepest excursion per bucket"), _("hands"), _("hands without a usable big blind are excluded")
        self.details.setText(
            f"{maximum} · {magnitude} bb{duration}\n"
            f"{peak} · {point_description(trace.peak)}\n"
            f"{trough} · {point_description(trace.trough)}\n"
            f"{recovery_label} · {recovery}\n"
            f"{bucket} · {trace.bucket_size} {hands} · {trace.missing_hands} {excluded}."
        )
