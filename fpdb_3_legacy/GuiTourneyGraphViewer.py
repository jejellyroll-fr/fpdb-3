#!/usr/bin/env python
from __future__ import annotations

# Copyright 2008-2011 Carl Gherardi
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
# In the "official" distribution you can find the license in agpl-3.0.txt.
import contextlib
import os
import sys
from time import time
from typing import Any

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QMessageBox, QSplitter, QVBoxLayout

from fpdb_3_legacy import Database, Filters, graph_money, gui_empty_state, text_scale
from fpdb_3_legacy.Filters import parse_tourney_buyin_key
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_number
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.plot_performance import enable_large_curve_rendering
from fpdb_3_legacy.report_layout import ReportLayout
from fpdb_3_legacy.tab_auto_load import AutoLoadedTab, TabAutoLoad

# import Charset


log = get_logger("gui_tourney_graph_viewer")

# A tournament tab still has something to show when only summaries were
# imported, so "empty database" means no hands *and* no tournaments.
_TOURNEY_TABLES = ("Hands", "Tourneys")


class GuiTourneyGraphViewer(AutoLoadedTab, QSplitter):
    def __init__(self, querylist, config, parent, colors, debug=True) -> None:
        """Constructor for GraphViewer."""
        QSplitter.__init__(self, parent)
        self.sql = querylist
        self.conf = config
        self.debug = debug
        self.parent = parent
        self.colors = colors
        self.db = Database.Database(self.conf, sql=self.sql)

        filters_display = {
            "Presets": True,
            "Heroes": True,
            "Sites": True,
            "Games": False,  # cash game
            "Tourney": True,
            "TourneyCat": True,
            "TourneyLim": True,
            "TourneyBuyin": True,
            "TourneyFormat": True,
            "Currencies": True,
            "Limits": False,
            "LimitSep": True,
            "LimitType": True,
            "Type": True,
            "UseType": "tour",
            "Seats": False,
            "SeatSep": True,
            "Dates": True,
            "Groups": False,
            "Button1": True,
        }

        self.filters = Filters.Filters(self.db, display=filters_display)
        self.filters.registerButton1Name(_("Refresh Graph"))
        self.filters.registerButton1Callback(self.generateGraph)
        self._auto_load = TabAutoLoad(self, lambda: self.generateGraph(None), "tourney-graph")

        scroll = self.filters.build_sidebar()  # Apply stays in view (#951)
        self.addWidget(scroll)

        self.graphFrame = QFrame()
        # The pane takes the theme's graph surface and the canvas paints itself in the
        # graph colours, as the ring graph viewer does (#1124).
        self.graphFrame.setObjectName("graphSurface")
        self.graphBox = QVBoxLayout()
        self.graphFrame.setLayout(self.graphBox)
        self.active_filters = self.filters.create_active_bar(apply_button=1)
        self.report_layout = ReportLayout(self.graphFrame, self.active_filters)
        # Export saves the graph on screen; it belongs beside it, not under the filters (#1088).
        self.export_button = self.filters.register_toolbar_action(
            self.active_filters,
            _("Export to File"),
            self.exportGraph,
            _("Save the graph on screen to a file"),
        )
        # Off by default: the line rebuilds and prices every all-in hand of the graph's tournaments (#446).
        self.icmCheck = QCheckBox(_("ICM $EV-adjusted line"))
        self.icmCheck.setToolTip(
            _(
                "The results with the luck of every priced all-in taken out, in prize equity. "
                "Slower: each all-in hand is rebuilt and priced."
            )
        )
        self.icmCheck.toggled.connect(self.icm_toggled)
        self.report_layout.add_control(self.icmCheck)
        self.icm_cache: dict[Any, float | None] = {}
        self.graph_rows: list[Any] = []
        self.addWidget(self.graphFrame)
        self.setStretchFactor(0, 0)
        self.setStretchFactor(1, 1)

        self.plot_widget: Any = None

        self.db.rollback()
        self.exportFile = None

    def close_owned_database(self) -> None:
        """Release the connection created for this tab."""
        with contextlib.suppress(Exception):
            self.db.disconnect()

    def clearGraphData(self) -> None:
        with contextlib.suppress(Exception):
            if self.plot_widget:
                self.report_layout.set_results(None)
                self.plot_widget.setParent(None)
                self.plot_widget = None

        # Declarative ChipEV-by-position curves, recomputed on each generate.
        self.chipev_curves: list[Any] = []

    def generateGraph(self, widget) -> None:
        request = self.filters.mark_applied()

        sitenos = []
        playerids = []

        sites = self.filters.getSites()
        heroes = self.filters.getHeroes()
        siteids = self.filters.getSiteIds()

        games = self.filters.getGames()
        names = ""

        log.debug(
            f"GuiTourneyGraphViewer.generateGraph called. Sites selected: {sites}, Heroes config: {heroes}, siteids: {siteids}, games: {games}"
        )

        # Every alias of the hero selected, or every player of a hero profile (#434):
        # see Filters.get_selected_players.
        for site, pid in self.filters.get_selected_players():
            playerids.append(pid)
            pname = self.db.get_player_name_by_id(pid) or str(pid)
            names = names + "\n" + pname + " on " + site

            actual_site_id = self.db.get_player_site_id(pid)
            if actual_site_id is not None:
                sitenos.append(actual_site_id)
                log.debug(f"GuiTourneyGraphViewer: Using resolved actual siteId {actual_site_id} for hero '{pname}'")
            else:
                sitenos.append(siteids[site])

        log.debug(
            f"GuiTourneyGraphViewer.generateGraph resolved sitenos: {sitenos}, playerids: {playerids}, names: {names!r}"
        )

        missing = gui_empty_state.missing_filter_reason(sites=sites, playerids=playerids)
        if missing is not None:
            # No query ran, so the plot and its chips stay the previous population's (#1087).
            self.filters.mark_failed(request)
            gui_empty_state.show_no_data(
                self,
                missing,
                context="Tournament graph",
                db=self.db,
                tables=_TOURNEY_TABLES,
            )
            self.db.rollback()
            return

        starttime = time()
        green, population = self.getData(playerids, sitenos, games)
        log.info(f"Graph generated in: {time() - starttime}")
        mixed_currency_profit = len(population) > 1

        self.clearGraphData()  # the previous canvas goes once a new answer is in
        if green is None or len(green) == 0:
            # An empty population is an answer about these filters, not a failed load.
            self.filters.mark_displayed(request)
            gui_empty_state.show_no_data(self, context="Tournament graph", db=self.db, tables=_TOURNEY_TABLES)
            self.db.rollback()
            return

        bg_color = self.colors["background"]
        fg_color = self.colors["foreground"]

        # Helper to determine if theme is dark
        def is_dark_color(hex_color: str) -> bool:
            hex_color = hex_color.lstrip("#")
            if len(hex_color) == 3:
                hex_color = "".join(c * 2 for c in hex_color)
            try:
                r = int(hex_color[0:2], 16)
                g = int(hex_color[2:4], 16)
                b = int(hex_color[4:6], 16)
                return (0.299 * r + 0.587 * g + 0.114 * b) < 128
            except (AttributeError, TypeError, ValueError):
                return True

        is_dark = is_dark_color(bg_color)

        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground(bg_color)
        self.plot_widget.showGrid(x=True, y=True, alpha=0.3)
        enable_large_curve_rendering(self.plot_widget)
        title = "Tournament Results" if mixed_currency_profit else f"Tournament Results{names}"
        self.plot_widget.setTitle(f"<span style='color:{fg_color}; font-size:11pt; font-weight:bold;'>{title}</span>")
        self.plot_widget.setLabel("bottom", "Tournaments", **{"color": fg_color, "font-size": "9pt"})
        self.plot_widget.setLabel("left", graph_money.axis_label(population), **{"color": fg_color, "font-size": "9pt"})
        # At the application text size, now and after every size change (#946).
        text_scale.scale_plot(self.plot_widget)

        border_color = "#2d3741" if is_dark else "#cbd5e1"
        zero_color = "#475569" if is_dark else "#94a3b8"

        axis_pen = pg.mkPen(color=border_color, width=1)
        self.plot_widget.getAxis("left").setPen(axis_pen)
        self.plot_widget.getAxis("bottom").setPen(axis_pen)
        self.plot_widget.getAxis("left").setTextPen(pg.mkPen(color=fg_color))
        self.plot_widget.getAxis("bottom").setTextPen(pg.mkPen(color=fg_color))

        if not mixed_currency_profit:
            legend = self.plot_widget.addLegend(offset=(10, 10))
            legend.setBrush(pg.mkBrush(color=bg_color))
            legend.setPen(pg.mkPen(color=border_color))

        self.plot_widget.addLine(y=0, pen=pg.mkPen(color=zero_color, width=1, style=Qt.PenStyle.DashLine))

        if mixed_currency_profit:
            note = pg.TextItem(
                text=_("Profit curves hidden: mixed currencies\n%(tournaments)d tournaments")
                % {"tournaments": len(green)},
                color=fg_color,
                anchor=(0.5, 0.5),
            )
            note.setPos(max(len(green) - 1, 1) / 2, 0)
            self.plot_widget.addItem(note)
            self.plot_widget.setXRange(0, max(len(green) - 1, 1), padding=0.1)
            self.plot_widget.setYRange(-1, 1, padding=0.1)
            self.plot_widget.getAxis("left").setTicks([[]])

        if is_dark:
            line_hands_color = "#22c55e"
            if "line_hands" in self.colors and self.colors["line_hands"] not in ("c", "g"):
                line_hands_color = self.colors["line_hands"]
        else:
            line_hands_color = "#15803d"
            if "line_hands" in self.colors and self.colors["line_hands"] not in ("c", "g"):
                line_hands_color = self.colors["line_hands"]

        if not mixed_currency_profit:
            self.plot_widget.plot(
                green,
                pen=pg.mkPen(color=line_hands_color, width=2.5),
                name=f"Tournaments: {format_number(len(green), 0)} | Profit: {graph_money.money_figure(green[-1], population)}",
            )

        chipev_curves = [] if mixed_currency_profit else getattr(self, "chipev_curves", [])
        if chipev_curves:
            curve_palette = ["#ff9f43", "#54a0ff", "#a55eea", "#fc5c65", "#00d2d3", "#fed330"]
            for idx, (label, values) in enumerate(chipev_curves):
                self.plot_widget.plot(
                    values,
                    pen=pg.mkPen(color=curve_palette[idx % len(curve_palette)], width=1.5),
                    name=f"{label}: {format_number(values[-1], 0)}",
                )

        if self.icmCheck.isChecked() and not mixed_currency_profit:
            self.plot_icm_line(playerids, population, "#38bdf8" if is_dark else "#0369a1")

        # The stretch, not the bar, takes whatever height is left over (#1084).
        self.report_layout.set_results(self.plot_widget)
        self.filters.mark_displayed(request)  # the chips and the export describe this plot

    def icm_toggled(self, _checked: bool) -> None:
        if self.plot_widget is not None:
            self.generateGraph(None)

    def plot_icm_line(self, playerids: list[int], population: tuple[str, ...], color: str) -> None:
        """Add the ICM $EV-adjusted line, priced from the rows the profit line was drawn from."""
        from fpdb_3_legacy import Hand
        from fpdb_3_legacy.tourney_icm_line import allin_hands, icm_line

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            line = icm_line(
                self.db,
                [(int(row[0]), float(row[1]) / 100.0) for row in self.graph_rows],
                allin_hands(self.db, playerids),
                lambda hand_id: Hand.hand_factory(hand_id, self.conf, self.db),
                cache=self.icm_cache,
            )
        except Exception:  # noqa: BLE001 - the profit line stands without it
            log.warning("GuiTourneyGraphViewer: the ICM line could not be computed", exc_info=True)
            return
        finally:
            self.db.rollback()
            QApplication.restoreOverrideCursor()
        if not line.values:
            return
        self.plot_widget.plot(
            np.array(line.values),
            pen=pg.mkPen(color=color, width=2, style=Qt.PenStyle.DashLine),
            name=_("ICM $EV-adjusted: %(total)s | %(priced)s of %(allins)s all-ins priced")
            % {
                "total": graph_money.money_figure(line.values[-1], population),
                "priced": format_number(line.priced, 0),
                "allins": format_number(line.allins, 0),
            },
        )

    def getData(self, names, sites, Tourneys):
        tmp = self.sql.query["tourneyGraphType"]
        start_date, end_date = self.filters.getDates()
        tourneys = self.filters.getTourneyTypes()
        tourneysCat = self.filters.getTourneyCat()
        tourneysLim = self.filters.getTourneyLim()
        tourneysBuyin = self.filters.getTourneyBuyin()

        log.debug(f"GuiTourneyGraphViewer.getData: names: {names}, sites: {sites}, Tourneys: {Tourneys}")
        log.debug(
            f"GuiTourneyGraphViewer.getData filters: start_date: {start_date}, end_date: {end_date}, tourneys: {tourneys}, tourneysCat: {tourneysCat}, tourneysLim: {tourneysLim}, tourneysBuyin: {tourneysBuyin}"
        )

        currencies = self.filters.getCurrencies()

        nametest = str(tuple(names))
        sitetest = str(tuple(sites))
        tourneystest = str(tuple(tourneys))

        def make_in_clause_sql(values, field_type="str"):
            if not values:
                return None

            if len(values) == 1:
                val = values[0]
                return f"('{val}')" if field_type == "str" else f"({val})"

            if field_type == "str":
                return str(tuple(values))
            return str(tuple(int(v) for v in values))

        currency_values = make_in_clause_sql(currencies, "str")
        currencytest = f"AND tt.currency in {currency_values}" if currency_values else ""
        # Knockouts or freezeouts (#447): every query this fills joins TourneyTypes as tt.
        from fpdb_3_legacy.tourney_format import format_condition

        currencytest = " ".join(
            (currencytest, format_condition(self.filters.getTourneyFormat(), self.db.backend == self.db.SQLITE))
        )
        tourneysCattest = make_in_clause_sql(tourneysCat, "str")
        tourneysLimtest = make_in_clause_sql(tourneysLim, "str")

        buyin_conditions = []
        for buyin_value in tourneysBuyin:
            if buyin_value == "None":
                continue
            buyin, fee, currency = parse_tourney_buyin_key(buyin_value)
            escaped_currency = currency.replace("'", "''")
            buyin_conditions.append(f"(tt.buyin = {buyin} AND tt.fee = {fee} AND tt.currency = '{escaped_currency}')")
        tourneysBuyintest = f"AND ({' OR '.join(buyin_conditions)})" if buyin_conditions else ""

        tourneystest = tourneystest.replace("None", '"None"')

        def apply_filters(query):
            """Substitute the shared tourney filter placeholders into a query."""
            query = query.replace("<player_test>", nametest)
            query = query.replace("<site_test>", sitetest)
            query = query.replace("<startdate_test>", start_date)
            query = query.replace("<enddate_test>", end_date)
            query = query.replace("<currency_test>", currencytest)
            query = query.replace(
                "AND tt.category in <tourney_cat>", f"AND tt.category in {tourneysCattest}" if tourneysCattest else ""
            )
            query = query.replace(
                "AND tt.limitType in <tourney_lim>", f"AND tt.limitType in {tourneysLimtest}" if tourneysLimtest else ""
            )
            query = query.replace("AND tt.buyin in <tourney_buyin>", tourneysBuyintest)
            query = query.replace("<tourney_test>", tourneystest)
            return query.replace(",)", ")")

        tmp = apply_filters(tmp)

        log.debug(f"GuiTourneyGraphViewer.getData: Executing SQL query:\n{tmp}")

        self.db.cursor.execute(tmp)
        winnings = self.db.cursor.fetchall()
        self.db.rollback()
        self.graph_rows = list(winnings)

        log.debug(f"GuiTourneyGraphViewer.getData: SQL query returned {len(winnings)} records.")

        # Declarative ChipEV-by-position curves (best-effort: never break the
        # main profit line if anything goes wrong here).
        self.chipev_curves = self.getChipEVCurves(apply_filters)

        if len(winnings) == 0:
            return None, ()

        green = np.array([float(x[1]) for x in winnings])
        greenline = green.cumsum()
        # The currencies the tournaments were paid in: a sum of two of them is in
        # neither, so the legend may not label it with one of them (#1140).
        return greenline / 100.0, graph_money.population_currencies(row[8] for row in winnings)

    def getChipEVCurves(self, apply_filters):
        """Compute the cumulative ChipEV-by-position curves for the hero.

        Returns a list of ``(label, values)`` tuples, one per descriptor whose
        ``series`` is cumulative, or ``[]`` if there are none or on any error.
        The curves are derived entirely from declarative descriptors, so adding
        a new position curve is a descriptor file, not code here.
        """
        try:
            from fpdb_3_legacy.stat_adapters import GraphAdapter
            from fpdb_3_legacy.stat_registry import get_registry

            descriptors = get_registry().series_for_scope("tour")
            if not descriptors:
                return []

            adapter = GraphAdapter(alias="hp")
            query = self.sql.query["tourneyChipEVByPosition"]
            query = query.replace("<chipev_columns>", adapter.select_clause(descriptors))
            query = apply_filters(query)

            self.db.cursor.execute(query)
            rows = self.db.cursor.fetchall()
            colnames = [d[0] for d in self.db.cursor.description]
            self.db.rollback()

            row_dicts = [dict(zip(colnames, r, strict=False)) for r in rows]
            curves = []
            for descriptor in descriptors:
                values = adapter.series_values(descriptor, row_dicts)
                if values and any(v != 0 for v in values):
                    curves.append((descriptor.label, values))
            log.info(f"GuiTourneyGraphViewer: computed {len(curves)} ChipEV-by-position curve(s)")
            return curves
        except Exception as exc:
            log.warning(f"GuiTourneyGraphViewer.getChipEVCurves failed (skipping curves): {exc}")
            self.db.rollback()
            return []

    def exportGraph(self) -> None:
        if self.plot_widget is None:
            return

        path = os.getcwd() + "/graph.png"
        pixmap = self.plot_widget.grab()
        pixmap.save(path)
        msg = QMessageBox()
        msg.setWindowTitle(_("FPDB 3 info"))
        mess = "Your graph is saved in " + path
        msg.setText(mess)
        msg.exec()


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    # Launch the tournament graph viewer GUI like the original
    import fpdb_3_legacy.Configuration as Configuration

    config = Configuration.Config()

    settings = {}

    settings.update(config.get_db_parameters())
    settings.update(config.get_import_parameters())
    settings.update(config.get_default_paths())

    from PySide6.QtWidgets import QApplication, QMainWindow

    app = QApplication([])
    import fpdb_3_legacy.SQL as SQL

    sql = SQL.Sql(db_server=settings["db-server"])

    colors = {
        "background": "#19232D",
        "foreground": "#9DA9B5",
        "grid": "#4D4D4D",
        "line_up": "g",
        "line_down": "r",
    }

    i = GuiTourneyGraphViewer(sql, config, None, colors)
    main_window = QMainWindow()
    main_window.setCentralWidget(i)
    main_window.show()
    main_window.resize(1400, 800)
    app.exec()
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
