"""Presentation of the two applied longitudinal reports."""

from __future__ import annotations

from math import ceil, log10

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem

from fpdb_3_legacy.color_contrast import GRAPHIC_MIN, readable_on
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency, format_number
from fpdb_3_legacy.research_longitudinal import EvCoverage, WindowReport
from fpdb_3_legacy.research_longitudinal_paired import PairedComparison
from fpdb_3_legacy.ring_stats.styles import get_theme_palette


def _number(value: float | None, *, signed: bool = False, decimals: int = 2) -> str:
    return _("Unavailable") if value is None else format_number(value, decimals, show_plus=signed)


def _money(value: float | None, currency: str | None, *, signed: bool = False) -> str:
    if value is None or currency is None:
        return _("Withheld")
    return format_currency(value / 100, currency, show_plus=signed)


def ev_text(ev: EvCoverage) -> str:
    """Describe the priced population and the separate usable-blind denominator."""
    counts = f"{format_number(ev.calculated_hands, 0)}/{format_number(ev.hands, 0)}"
    if ev.coverage is None:
        coverage = _("Unavailable")
    else:
        percent = ev.coverage * 100
        decimals = max(4, 2 - int(ceil(log10(percent)))) if 0 < percent < 1 else 1
        coverage = f"{format_number(percent, decimals)}%"
    rate = _("Unavailable") if ev.ev_bb_per_100 is None else f"{format_number(ev.ev_bb_per_100)} bb/100"
    return (
        f"{rate} · {counts} ({coverage})\n"
        + _("Priced hands with a usable blind")
        + f": {format_number(ev.bb_calculated_hands, 0)}"
    )


def rake_text(report: WindowReport) -> str:
    """Withhold money across currencies and for an empty window."""
    if len(report.currencies) > 1:
        return _("Withheld (multiple currencies)")
    if not report.hands:
        return _("Unavailable")
    return _money(report.rake_minor, report.currency)


def rewards_text(report: WindowReport) -> str:
    """Translate the stored status without inferring rewards."""
    if report.rewards_status == "not_recorded":
        return _("Not recorded")
    return _("Unavailable")


class LongitudinalSummary(QTableWidget):
    """Render a computed comparison without querying the database."""

    def __init__(self, parent=None):
        super().__init__(11, 4, parent)
        palette = get_theme_palette()
        ground = palette["sidebar"]
        ink = readable_on(palette["text"], ground)
        border = readable_on(palette["border"], ground, GRAPHIC_MIN)
        header = palette["accent"]
        header_ink = readable_on(palette["highlighted_text"], header)
        self.setStyleSheet(
            f"QTableWidget {{ background-color: {ground}; color: {ink}; gridline-color: {border}; }}"
            f"QTableWidget::item {{ color: {ink}; }}"
            f"QHeaderView::section {{ background-color: {header}; color: {header_ink}; }}"
        )
        self.setAccessibleName(_("Period comparison"))
        self.setHorizontalHeaderLabels([_("Measure"), _("A"), _("B"), _("B − A")])
        self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.clear_comparison()

    def clear_comparison(self) -> None:
        """Remove all figures when the applied selection changes."""
        self.clearContents()
        self.setVisible(False)

    def show_comparison(self, comparison: PairedComparison) -> None:
        """Use each report's own units and withhold incompatible money differences."""
        a, b = comparison.before, comparison.after
        same_currency = a.currency is not None and a.currency == b.currency
        currency = a.currency if same_currency else None

        def difference(first, second):
            return None if first is None or second is None else second - first

        rows = (
            (_("Hands"), _number(a.hands, decimals=0), _number(b.hands, decimals=0),
             _number(b.hands - a.hands, signed=True, decimals=0)),
            (_("Sessions"), _number(a.sessions, decimals=0), _number(b.sessions, decimals=0),
             _number(b.sessions - a.sessions, signed=True, decimals=0)),
            (_("Hands with a big blind"), _number(a.bb_hands, decimals=0), _number(b.bb_hands, decimals=0),
             _number(b.bb_hands - a.bb_hands, signed=True, decimals=0)),
            (_("Realized bb/100"), _number(a.bb_per_100), _number(b.bb_per_100),
             _number(comparison.delta_bb_per_100, signed=True)),
            (_("Profit"), _money(a.profit_minor, a.currency, signed=True),
             _money(b.profit_minor, b.currency, signed=True),
             _money(difference(a.profit_minor, b.profit_minor), currency, signed=True)),
            (_("Total bb"), _number(a.profit_bb, signed=True), _number(b.profit_bb, signed=True),
             _number(difference(a.profit_bb, b.profit_bb), signed=True)),
            (_("Maximum drop (bb)"), _number(a.max_drawdown_bb), _number(b.max_drawdown_bb),
             _number(difference(a.max_drawdown_bb, b.max_drawdown_bb), signed=True)),
            (_("Maximum drop (money)"), _money(a.max_drawdown_minor, a.currency),
             _money(b.max_drawdown_minor, b.currency),
             _money(difference(a.max_drawdown_minor, b.max_drawdown_minor), currency, signed=True)),
            (_("All-in adjusted EV"), ev_text(a.ev), ev_text(b.ev), _("Unavailable")),
            (_("Rake"), rake_text(a), rake_text(b), _("—")),
            (_("Rewards / rakeback"), rewards_text(a), rewards_text(b), _("—")),
        )
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.setItem(row, column, item)
        self.resizeRowsToContents()
        height = self.horizontalHeader().height() + sum(self.rowHeight(row) for row in range(self.rowCount()))
        self.setFixedHeight(height + 2 * self.frameWidth())
        self.setVisible(True)
