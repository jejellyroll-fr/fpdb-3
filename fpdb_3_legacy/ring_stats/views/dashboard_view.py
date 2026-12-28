"""dashboard_view.py

Affiche l'onglet principal 'Tableau de Bord' avec les KPI Cards, la jauge de Gap,
et le graphique de profit cumulé Matplotlib.
"""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QVBoxLayout, QWidget

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_number
from fpdb_3_legacy.plot_performance import enable_large_curve_rendering
from fpdb_3_legacy.ring_stats.money import format_by_currency, net_totals, tone
from fpdb_3_legacy.ring_stats.styles import get_theme_palette
from fpdb_3_legacy.ring_stats.views.widgets import GapMeter, KpiCard


class ProfitGraphWidget(pg.PlotWidget):
    """Widget pyqtgraph performant pour le graphique de profit cumulé."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.showGrid(x=True, y=True, alpha=0.3)
        enable_large_curve_rendering(self)
        self.update_style()

    def update_style(self) -> None:
        """Adapte les couleurs au thème courant de l'application."""
        c = get_theme_palette()
        bg_color = c.get("sidebar", "#1a202c")
        text_color = c.get("text", "#edf2f7")
        grid_color = c.get("grid", "#4a5568")

        self.setBackground(bg_color)
        title = _("Profit over time")
        self.setTitle(f"<span style='color:{text_color}; font-size:10pt; font-weight:bold;'>{title}</span>")
        self.setLabel("left", "Profit ($ / BB)", **{"color": text_color, "font-size": "8pt"})
        self.setLabel("bottom", _("Hands played"), **{"color": text_color, "font-size": "8pt"})
        axis_pen = pg.mkPen(color=grid_color, width=1)
        self.getAxis("left").setPen(axis_pen)
        self.getAxis("bottom").setPen(axis_pen)
        self.getAxis("left").setTextPen(pg.mkPen(color=text_color))
        self.getAxis("bottom").setTextPen(pg.mkPen(color=text_color))

    def plot_profit_data(self, profits: tuple[np.ndarray, ...] | list[float], hands: list[int]) -> None:
        """Trace les courbes de profit cumulé, dont le net hors splash."""
        self.clear()
        self.update_style()

        if not profits:
            return

        c = get_theme_palette()
        color_up = c.get("graph_up", "#48bb78")
        color_down = c.get("graph_down", "#f56565")
        border_color = c.get("border", "#4a5568")

        if isinstance(profits, tuple) and len(profits) in (4, 5):
            green, blue, red, ev = profits[:4]
            nosplash = profits[4] if len(profits) == 5 else np.array([])
        else:
            green = np.cumsum(profits)
            blue = np.array([])
            red = np.array([])
            ev = np.array([])
            nosplash = np.array([])

        if len(green) == 0:
            return

        x = np.arange(len(green))

        # Ajouter la légende
        legend = self.addLegend(offset=(10, 10))
        legend.setBrush(pg.mkBrush(color=c.get("sidebar", "#1a202c")))
        legend.setPen(pg.mkPen(color=border_color))

        # Ligne zéro
        self.addLine(y=0, pen=pg.mkPen(color=border_color, width=1, style=Qt.PenStyle.DashLine))

        # 1. Net Profit (Vert)
        self.plot(x, green, pen=pg.mkPen(color=color_up, width=2), name="Net Profit")

        # 2. Showdown Profit (Bleu)
        if len(blue) > 0:
            self.plot(
                x,
                blue,
                pen=pg.mkPen(color=c.get("graph_showdown", "#3182ce"), width=1.5, style=Qt.PenStyle.DashLine),
                name="Showdown",
            )

        # 3. Non-Showdown Profit (Rouge)
        if len(red) > 0:
            self.plot(
                x, red, pen=pg.mkPen(color=color_down, width=1.5, style=Qt.PenStyle.DashLine), name="Non-Showdown"
            )

        # 4. All-In EV (Orange)
        if len(ev) > 0 and not np.all(ev == 0):
            self.plot(x, ev, pen=pg.mkPen(color=c.get("graph_ev", "#dd6b20"), width=1.5), name="All-In EV")

        if len(nosplash) > 0 and not np.array_equal(nosplash, green):
            self.plot(
                x,
                nosplash,
                pen=pg.mkPen(color=c.get("graph_no_splash", "#ed8936"), width=1.5, style=Qt.PenStyle.DashLine),
                name="Net profit excluding splash",
            )


class DashboardTab(QWidget):
    """Onglet Dashboard principal."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        # Layout principal
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(16)

        # 1. Grille des KPI Cards (Top)
        kpi_container = QWidget()
        self.kpi_layout = QGridLayout(kpi_container)
        self.kpi_layout.setContentsMargins(0, 0, 0, 0)
        self.kpi_layout.setSpacing(12)

        # KPI Cards individuelles
        self.card_hands = KpiCard(_("Hands played"), "—")
        self.card_net = KpiCard(_("Net profit"), "—", value_type="normal")
        self.card_bb100 = KpiCard("BB/100", "—")
        self.card_vpip = KpiCard("VPIP", "—")
        self.card_pfr = KpiCard("PFR", "—")
        self.card_3bet = KpiCard("3Bet", "—")
        self.card_agg = KpiCard(_("Aggression (AF)"), "—")
        self.card_cbet = KpiCard("C-bet", "—")
        self.card_wtsd = KpiCard("WTSD", "—")
        self.card_wsd = KpiCard("W$SD", "—")
        self.cards = (
            self.card_net,
            self.card_hands,
            self.card_bb100,
            self.card_vpip,
            self.card_pfr,
            self.card_3bet,
            self.card_agg,
            self.card_cbet,
            self.card_wtsd,
            self.card_wsd,
        )
        self._columns = 0
        self._arrange_cards(3)

        layout.addWidget(kpi_container)

        # 2. Section GapMeter
        gap_box = QVBoxLayout()
        gap_box.setSpacing(4)
        self.gap_label = QLabel(_("Preflop Profile (VPIP vs PFR)"))
        c = get_theme_palette()
        self.gap_label.setStyleSheet(
            f"font-size: 11px; font-weight: bold; text-transform: uppercase; color: {c.get('muted_text', '#a0aec0')};"
        )
        self.gap_meter = GapMeter(0.0, 0.0)
        gap_box.addWidget(self.gap_label)
        gap_box.addWidget(self.gap_meter)

        layout.addLayout(gap_box)

        # 3. Graphique de Profit
        self.canvas = ProfitGraphWidget(self)
        layout.addWidget(self.canvas, 1)  # Prend tout l'espace disponible verticalement
        self.graph_status = QLabel()
        self.graph_status.setWordWrap(True)
        self.graph_status.hide()
        layout.addWidget(self.graph_status, 1)

    def _arrange_cards(self, columns: int) -> None:
        if self._columns == columns:
            return
        self._columns = columns
        for index, card in enumerate(self.cards):
            self.kpi_layout.removeWidget(card)
            self.kpi_layout.addWidget(card, index // columns, index % columns)
        for column in range(4):
            self.kpi_layout.setColumnStretch(column, int(column < columns))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        width = event.size().width()
        self._arrange_cards(4 if width >= 1000 else 3 if width >= 650 else 2)

    def update_data(self, summary_stats: dict, profits: list[float]) -> None:
        """Met à jour les KPI cards, la jauge de gap, et redessine le graphique."""
        # 1. Mise à jour des cartes KPI
        hands = summary_stats.get("hands", 0)
        # The initial card is unavailable until a load or an explicit clear.
        self.card_hands.set_value(format_number(hands, 0))

        # One amount per currency: dollars and euros are never added together.
        totals = net_totals(summary_stats)
        self.card_net.set_value(format_by_currency(totals) if totals else "—", value_type=tone(totals))
        self.card_net.setToolTip(
            _("Results in several currencies are shown side by side, never added together.") if len(totals) > 1 else "",
        )

        def display(key, decimals=1, percent=False):
            value = summary_stats.get(key)
            if value is None or value == -999:
                return "—"
            return format_number(value, decimals) + ("%" if percent else "")

        self.card_vpip.set_value(display("vpip", percent=True))
        self.card_pfr.set_value(display("pfr", percent=True))
        self.card_3bet.set_value(display("pf3", percent=True))
        self.card_agg.set_value(display("aggfac", 2))
        self.card_bb100.set_value(display("bbper100"))
        self.card_cbet.set_value(display("cbet", percent=True))
        self.card_wtsd.set_value(display("wtsd", percent=True))
        self.card_wsd.set_value(display("wsd", percent=True))

        # 2. Mise à jour du GapMeter
        self.gap_meter.setVisible(summary_stats.get("vpip") is not None and summary_stats.get("pfr") is not None)
        self.gap_label.setVisible(not self.gap_meter.isHidden())
        self.gap_meter.set_values(summary_stats.get("vpip") or 0.0, summary_stats.get("pfr") or 0.0)

        # 3. Mise à jour du graphique de profit
        show_graph = len(totals) == 1 and bool(profits)
        self.canvas.setVisible(show_graph)
        self.graph_status.setVisible(not show_graph)
        if not show_graph:
            self.graph_status.setText(
                _("Select one currency to display the profit graph.")
                if len(totals) > 1
                else _("Profit graph unavailable.")
            )
        self.canvas.plot_profit_data(profits if show_graph else [], list(range(len(profits))))

    def refresh_theme(self, colors=None, theme_colors=None) -> None:
        """Force la mise à jour graphique lors d'un changement de thème."""
        c = get_theme_palette()
        muted = c.get("muted_text", "#a0aec0")
        self.gap_label.setStyleSheet(f"font-size: 11px; font-weight: bold; text-transform: uppercase; color: {muted};")
        self.canvas.update_style()
        self.gap_meter.update()
