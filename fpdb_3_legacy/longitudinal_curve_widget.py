"""Display cumulative session results for an applied paired study."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QLabel, QVBoxLayout, QWidget

from fpdb_3_legacy.color_contrast import GRAPHIC_MIN, readable_on
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_date, format_number
from fpdb_3_legacy.longitudinal_curves import PairedCurves, SessionSample
from fpdb_3_legacy.ring_stats.styles import get_theme_palette


def curve_bounds(curves: PairedCurves) -> tuple[float, float, int]:
    """Use one scale and session ordinal for both periods, including zero."""
    values = [0.0, *(sample.close_bb for sample in (*curves.before, *curves.after) if sample.close_bb is not None)]
    low, high = min(values), max(values)
    if low == high:
        high = low + 1
    return low, high, max(len(curves.before), len(curves.after), 1)


class CurvePlot(QWidget):
    """Plot each period from zero, stopping at its last available session."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.curves = PairedCurves((), ())
        self.setMinimumHeight(155)
        self.setAccessibleName(_("Cumulative big blinds by session"))

    def set_curves(self, curves: PairedCurves) -> None:
        self.curves = curves
        self.update()

    def paintEvent(self, _event):  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        if not self.curves.before and not self.curves.after:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = get_theme_palette()
        ground = palette["base"]
        painter.fillRect(self.rect(), QColor(ground))
        ink = QColor(readable_on(palette["text"], ground))
        accent = QColor(readable_on(palette["accent"], ground, GRAPHIC_MIN))
        rect = QRectF(62, 12, max(1, self.width() - 82), max(1, self.height() - 40))
        low, high, count = curve_bounds(self.curves)

        def point(number: int, value: float) -> QPointF:
            return QPointF(rect.left() + number / count * rect.width(),
                           rect.bottom() - (value - low) / (high - low) * rect.height())

        painter.setPen(QPen(ink, 1, Qt.PenStyle.DotLine))
        painter.drawLine(point(0, 0), point(count, 0))
        painter.drawText(QPointF(2, point(0, 0).y() + 4), "0 bb")
        painter.drawText(QPointF(rect.left(), self.height() - 5), "0")
        painter.drawText(QPointF(rect.right() - 20, self.height() - 5), str(count))
        for samples, style, color in ((self.curves.before, Qt.PenStyle.SolidLine, ink),
                                      (self.curves.after, Qt.PenStyle.DashLine, accent)):
            painter.setPen(QPen(color, 2, style))
            previous: QPointF | None = point(0, 0)
            for sample in samples:
                if sample.close_bb is None:
                    previous = None
                    continue
                current = point(sample.quote.number, sample.close_bb)
                if previous is not None:
                    painter.drawLine(previous, current)
                painter.drawEllipse(current, 3, 3)
                previous = current
        painter.end()


def sample_text(sample: SessionSample) -> str:
    quote = sample.quote
    value = (_("Unavailable") if sample.close_bb is None else format_number(sample.close_bb, 2, show_plus=True))
    session, hands = _("Session"), _("hands")
    return (f"{sample.period} · {session} {quote.number} · {format_date(quote.start)} · "
            f"{value} bb · {quote.hands} {hands}")


class PairedCurveWidget(QWidget):
    """A shared plot and an accessible session selector over the applied samples."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.curves = PairedCurves((), ())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.caption = QLabel("")
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)
        self.plot = CurvePlot()
        layout.addWidget(self.plot)
        self.selector = QComboBox()
        self.selector.setAccessibleName(_("Inspect a period and session"))
        layout.addWidget(self.selector)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail)
        self.selector.currentIndexChanged.connect(self._selection_changed)
        self.clear_comparison()

    def clear_comparison(self) -> None:
        self.curves = PairedCurves((), ())
        self.plot.set_curves(self.curves)
        self.selector.clear()
        self.detail.clear()
        self.caption.clear()
        self.hide()

    def show_comparison(self, curves: PairedCurves, *, mixed_stakes: bool) -> None:
        self.curves = curves
        self.plot.set_curves(curves)
        self.caption.setText(
            _("Cumulative result within each period in bb. Both start at zero. "
              "Horizontal axis shows session number. A is solid and B is dashed.")
        )
        if mixed_stakes:
            self.caption.setText(self.caption.text() + " " + _("Stakes vary within a period."))
        self.selector.clear()
        for sample in (*curves.before, *curves.after):
            self.selector.addItem(sample_text(sample), sample.key)
        self._selection_changed()
        self.show()

    def _selection_changed(self, *_args) -> None:
        key = self.selector.currentData()
        sample = self.curves.sample(*key) if key else None
        self.detail.setText(sample.unavailable_reason if sample and sample.unavailable_reason else "")
