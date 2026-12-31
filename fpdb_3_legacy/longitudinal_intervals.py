"""Shared-scale presentation of longitudinal uncertainty intervals."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QToolButton, QVBoxLayout, QWidget

from fpdb_3_legacy.color_contrast import GRAPHIC_MIN, readable_on
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_number
from fpdb_3_legacy.research_longitudinal import Uncertainty
from fpdb_3_legacy.research_longitudinal_paired import PairedComparison
from fpdb_3_legacy.ring_stats.styles import get_theme_palette


@dataclass(frozen=True)
class IntervalRow:
    label: str
    estimate: float | None
    interval: Uncertainty

    @property
    def contains_zero(self) -> bool | None:
        low, high = self.interval.low, self.interval.high
        return None if low is None or high is None or not isfinite(low) or not isfinite(high) else low <= 0 <= high


def interval_rows(comparison: PairedComparison) -> tuple[IntervalRow, ...]:
    """Use the paired estimator for the change, independently of marginal intervals."""
    return (
        IntervalRow(_("A"), comparison.before.bb_per_100, comparison.before.uncertainty),
        IntervalRow(_("B"), comparison.after.bb_per_100, comparison.after.uncertainty),
        IntervalRow(_("B − A"), comparison.delta_bb_per_100, comparison.interval),
    )


def interval_scale(rows: tuple[IntervalRow, ...]) -> tuple[float, float]:
    """Include zero, every finite endpoint and every observed estimate."""
    values = [0.0]
    for row in rows:
        values.extend(value for value in (row.estimate, row.interval.low, row.interval.high)
                      if value is not None and isfinite(value))
    low, high = min(values), max(values)
    if low == high:
        return low - 1, high + 1
    padding = (high - low) * 0.06
    return low - padding, high + padding


def _value(value: float | None) -> str:
    if value is None or not isfinite(value):
        return _("Unavailable")
    decimals = 6 if 0 < abs(value) < 0.00005 else 4
    return format_number(value, decimals, show_plus=True)


def interval_description(row: IntervalRow) -> str:
    """Text equivalent for the chart, including the unrounded zero test."""
    interval = row.interval
    if row.contains_zero is None:
        unavailable = _("Interval unavailable")
        limits = f"{unavailable} · {interval.reason or interval.status}"
    else:
        zero = _("includes zero") if row.contains_zero else _("excludes zero")
        resamples = _("resamples")
        limits = (f"[{_value(interval.low)}, {_value(interval.high)}] bb/100 · "
                  f"{format_number(interval.level * 100, 0)}% · {interval.replicates} "
                  f"{resamples} · {interval.unit} · {zero}")
    return f"{row.label} · {_value(row.estimate)} bb/100 · {limits}"


class IntervalPlot(QWidget):
    """Draw intervals on one axis. Text equivalents are provided by the parent."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: tuple[IntervalRow, ...] = ()
        self.setMinimumHeight(104)
        self.setAccessibleName(_("Intervals on a shared bb/100 scale"))

    def set_rows(self, rows: tuple[IntervalRow, ...]) -> None:
        self.rows = rows
        self.setAccessibleDescription("\n".join(interval_description(row) for row in rows))
        self.update()

    def paintEvent(self, _event):  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        if not self.rows:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = get_theme_palette()
        ground = palette["base"]
        painter.fillRect(self.rect(), QColor(ground))
        ink = QColor(readable_on(palette["text"], ground))
        highlight = QColor(readable_on(palette["accent"], ground, GRAPHIC_MIN))
        rect = QRectF(52, 18, max(1, self.width() - 68), max(1, self.height() - 24))
        low, high = interval_scale(self.rows)

        def x(value):
            return rect.left() + (value - low) / (high - low) * rect.width()

        pen = QPen(ink, 1, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawLine(QPointF(x(0), rect.top()), QPointF(x(0), rect.bottom()))
        painter.drawText(QPointF(x(0) - 4, 13), "0")
        for index, row in enumerate(self.rows):
            y = rect.top() + (index + 0.5) * rect.height() / len(self.rows)
            painter.setPen(QPen(ink, 2))
            painter.drawText(QPointF(3, y + 4), row.label)
            interval = row.interval
            if row.contains_zero is not None:
                painter.drawLine(QPointF(x(interval.low), y), QPointF(x(interval.high), y))
                for endpoint in (interval.low, interval.high):
                    painter.drawLine(QPointF(x(endpoint), y - 5), QPointF(x(endpoint), y + 5))
            if row.estimate is not None and isfinite(row.estimate):
                painter.setBrush(highlight)
                painter.drawEllipse(QPointF(x(row.estimate), y), 4, 4)
        painter.end()


class LongitudinalIntervals(QWidget):
    """Chart, readable values and an explanation of the actual estimators."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.plot = IntervalPlot()
        layout.addWidget(self.plot)
        self.values = QLabel("")
        self.values.setWordWrap(True)
        self.values.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.values)
        self.help_button = QToolButton()
        self.help_button.setText(_("How to read these intervals"))
        self.help_button.setCheckable(True)
        layout.addWidget(self.help_button)
        self.help_text = QLabel(
            _("Each interval resamples sessions within its period. The change interval resamples both periods "
              "and calculates their difference in each replicate. Dependence across periods is not modeled. "
              "Overlap of the individual intervals does not determine the interval of the change. "
              "These figures describe the observed sample and do not establish a change in skill.")
        )
        self.help_text.setWordWrap(True)
        self.help_text.hide()
        self.help_button.toggled.connect(self.help_text.setVisible)
        layout.addWidget(self.help_text)
        self.clear_comparison()

    def clear_comparison(self) -> None:
        self.plot.set_rows(())
        self.values.clear()
        self.setVisible(False)

    def show_comparison(self, comparison: PairedComparison) -> None:
        rows = interval_rows(comparison)
        self.plot.set_rows(rows)
        low, high = interval_scale(rows)
        label = _("Shared scale")
        scale = f"{label} · {_value(low)} to {_value(high)} bb/100"
        self.values.setText("\n".join([scale, *(interval_description(row) for row in rows)]))
        self.setVisible(True)
