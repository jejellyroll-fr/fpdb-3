#!/usr/bin/env python
from __future__ import annotations

# Copyright 2008-2011 Steffen Schaumburg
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
import sys
from datetime import datetime
from time import time
from typing import Any

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QSortFilterProxyModel, Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QSplitter,
    QTableView,
    QVBoxLayout,
)

from fpdb_3_legacy import Database, Filters, GuiHandViewer, gui_empty_state, text_scale
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.hand_review_counts import SessionReview, session_reviews
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency, format_datetime, format_number
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.report_layout import ReportLayout
from fpdb_3_legacy.ring_stats.base import DbWorker
from fpdb_3_legacy.session_analytics import (
    SessionMetrics,
    build_session_graph_quotes,
    build_sessions,
    summarize_sessions,
)
from fpdb_3_legacy.tab_auto_load import AutoLoadedTab, TabAutoLoad
from fpdb_3_legacy.table_export import install_table_export

log = get_logger("gui_session_viewer")
DEBUG = False


class GuiSessionViewer(AutoLoadedTab, QSplitter):  # pylint: disable=too-many-instance-attributes  # Qt page
    def __init__(self, config, querylist, mainwin, owner, colors, debug=True) -> None:
        QSplitter.__init__(self, mainwin)
        self.debug = debug
        self.conf = config
        self.sql = querylist
        self.window = mainwin
        self.owner: Any = owner
        self.colors = colors

        self.liststore: Any = None

        self.MYSQL_INNODB = 2
        self.PGSQL = 3
        self.SQLITE = 4

        self.canvas: Any = None
        self.graphBox: Any = None
        self._db_worker: DbWorker | None = None
        self._db_worker_generation = 0
        self.session_metrics: list[SessionMetrics] = []
        # Per session: its favorite hands and those still to review (#977).
        self.session_reviews: list[SessionReview] = []

        # create new db connection to avoid conflicts with other threads
        self.db = Database.Database(self.conf, sql=self.sql)
        self.cursor = self.db.cursor

        settings = {}
        settings.update(self.conf.get_db_parameters())
        settings.update(self.conf.get_import_parameters())

        # text used on screen stored here so that it can be configured
        self.filterText = {"handhead": _("Hand Breakdown for all levels listed above")}

        filters_display = {
            "Presets": True,
            "Heroes": True,
            "Sites": True,
            "Games": True,
            "Currencies": True,
            "Limits": True,
            "LimitSep": True,
            "LimitType": True,
            "Type": True,
            "UseType": "ring",
            "Seats": True,
            "SeatSep": False,
            "Dates": True,
            "Groups": False,
            "GroupsAll": False,
            "Button1": True,
            "Button2": False,
        }

        self.filters = Filters.Filters(self.db, display=filters_display)
        self.filters.registerButton1Name("_Refresh")
        self.filters.registerButton1Callback(self.refreshStats)
        self._auto_load = TabAutoLoad(self, lambda: self.refreshStats(False), "session-stats")

        scroll = self.filters.build_sidebar()  # Apply stays in view (#951)

        self.columns = [
            (1.0, "Session"),
            (1.0, "Hands"),
            (1.0, "BB hands"),
            (0.5, "Start"),
            (0.5, "End"),
            (1.0, "Duration"),
            (1.0, "Hands/hour"),
            (1.0, "Profit"),
            (1.0, "Profit (BB)"),
            (1.0, "bb/100"),
            (1.0, "All-in EV"),
            (1.0, "All-in EV (BB)"),
            (1.0, "EV bb/100"),
            (1.0, "EV difference"),
            (1.0, "Peak"),
            (1.0, "Low"),
            (1.0, "Max drawdown"),
            (1.0, "BB/hour"),
            (1.0, "Currency/hour"),
            (1.0, "Favorites"),
            (1.0, "To review"),
        ]

        self.detailFilters: list[Any] = []

        self.stats_frame = QFrame()
        self.stats_frame.setObjectName("statsSurface")
        self.stats_frame.setLayout(QVBoxLayout())
        self.view: Any = None
        self.plot_widget: Any = None
        self.times: list[tuple[int, ...]] = []
        heading = QLabel(self.filterText["handhead"])
        heading.setWordWrap(True)
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stats_frame.layout().addWidget(heading)
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self.summary_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stats_frame.layout().addWidget(self.summary_label)

        self.main_vbox = QSplitter(Qt.Orientation.Vertical)

        self.graphBox = QFrame()
        # The panel takes the theme's canvas colour; the plot paints the graph's own
        # background itself. Painting the panel in the graph colours put the applied-filter
        # bar on them, where the theme's ink was unreadable (#1124).
        self.graphBox.setObjectName("graphCanvasPanel")
        self.graphBox.setLayout(QVBoxLayout())
        self.active_filters = self.filters.create_active_bar(apply_button=1)
        self.report_layout = ReportLayout(self.graphBox, self.active_filters)

        self.addWidget(scroll)
        self.addWidget(self.main_vbox)
        self.setStretchFactor(0, 0)
        self.setStretchFactor(1, 1)
        self.main_vbox.addWidget(self.graphBox)
        self.main_vbox.addWidget(self.stats_frame)

    def close_owned_database(self) -> None:
        """Release the connection created for this tab."""
        with contextlib.suppress(Exception):
            self.db.disconnect()

    def shutdown_workers(self) -> None:
        """Drop the answer of a query this tab started: it is being closed (#1087).

        ``close_tab`` calls this before the widget is deleted, so a worker that finishes
        afterwards finds no request to complete and cannot reach a half-destroyed page.
        """
        request = self.filters.last_request
        self._invalidate_session_worker()
        if request is not None:
            self.filters.mark_cancelled(request)

    def refreshStats(self, checkState) -> None:
        request = self.filters.mark_applied()
        log.debug("GuiSessionViewer.refreshStats called with checkState: %s", checkState)
        if self.view:
            self.stats_frame.layout().removeWidget(self.view)
            self.view.setParent(None)
        self.fillStatsFrame(self.stats_frame, request)

    def fillStatsFrame(self, frame, request) -> None:  # pylint: disable=invalid-name  # the reports' own load entry point
        sites = self.filters.getSites()
        heroes = self.filters.getHeroes()
        siteids = self.filters.getSiteIds()
        games = self.filters.getGames()
        currencies = self.filters.getCurrencies()
        limits = self.filters.getLimits()
        seats = self.filters.getSeats()
        sitenos = []
        playerids = []

        log.debug(
            "GuiSessionViewer.fillStatsFrame called. sites: %s, heroes: %s, siteids: %s, games: %s, currencies: %s, limits: %s, seats: %s",
            sites,
            heroes,
            siteids,
            games,
            currencies,
            limits,
            seats,
        )

        # Every alias of the hero selected, or every player of a hero profile (#434):
        # see Filters.get_selected_players.
        for site, pid in self.filters.get_selected_players():
            playerids.append(pid)
            actual_site_id = self.db.get_player_site_id(pid)
            if actual_site_id is not None:
                sitenos.append(actual_site_id)
                log.debug(
                    "GuiSessionViewer.fillStatsFrame: Using resolved actual siteId %s for hero playerId %s",
                    actual_site_id,
                    pid,
                )
            else:
                sitenos.append(siteids[site])

        log.debug("GuiSessionViewer.fillStatsFrame resolved sitenos: %s, playerids: %s", sitenos, playerids)

        missing = gui_empty_state.missing_filter_reason(
            sites=sites,
            playerids=playerids,
            limits=limits,
            games=games,
            currencies=currencies,
        )
        if missing is not None:
            # No query ran: the sidebar describes no population of this report any more (#1087).
            self._invalidate_session_worker()
            self.session_metrics = []
            self.times = []
            self.summary_label.clear()
            self.clearGraphData()
            self.filters.mark_failed(request)
            self.filters.clear_applied()
            gui_empty_state.show_no_data(self, missing, context="Session viewer", db=self.db)
            self.db.rollback()
            return

        self.createStatsPane(
            frame,
            request,
            playerids,
            sitenos,
            games,
            currencies,
            limits,
            seats,
        )

    def createStatsPane(
        self,
        frame,
        request,
        playerids,
        sitenos,
        games,
        currencies,
        limits,
        seats,
    ) -> None:
        starttime = time()
        q = self.build_session_query(playerids, sitenos, games, currencies, limits, seats)

        self._invalidate_session_worker()
        worker_generation = self._db_worker_generation

        worker = DbWorker(self.db, "sessionStats", q)
        # The answer comes back after an automatic load has returned: decide now (#943).
        quiet = gui_empty_state.is_automatic_load(self)
        self._db_worker = worker

        def _on_query_finished(name, results_rows, colnames):
            if self._db_worker is not worker or self._db_worker_generation != worker_generation:
                return
            if not self.filters.is_current_request(request):
                return  # a newer apply replaced this one: its answer must not be shown (#1087)
            hands = list(results_rows) if results_rows else []
            log.debug("GuiSessionViewer DbWorker finished: returned %d hands.", len(hands))
            if not hands:
                self.session_metrics = []
                self.times = []
                self.summary_label.setText("")
                self.clearGraphData()
                if self.canvas:
                    self.canvas.setParent(None)
                    self.canvas = None
                # An empty population is an answer about these filters, not a failed load.
                self.filters.mark_displayed(request)
                gui_empty_state.show_no_data(self, context="Session viewer", db=self.db, quiet=quiet)
                with contextlib.suppress(Exception):
                    self.db.rollback()
                return

            (results, quotes) = self.process_session_hands(hands)
            if not results or not quotes:
                self.filters.mark_displayed(request)  # the hands read into no session at all
                self.clearGraphData()
                if self.canvas:
                    self.canvas.setParent(None)
                    self.canvas = None
                gui_empty_state.show_no_data(self, context="Session viewer", db=self.db, quiet=quiet)
                with contextlib.suppress(Exception):
                    self.db.rollback()
                return

            if DEBUG:
                for x in quotes:
                    log.debug(f"start {x[1]}\tend {x[2]}\thigh {x[3]}\tlow {x[4]}")

            self.generateGraph(quotes, currencies)
            self.addTable(frame, results)
            self.filters.mark_displayed(request)
            with contextlib.suppress(Exception):
                self.db.rollback()
            log.info("[PERF] GuiSessionViewer Stats page displayed in %4.2f seconds", time() - starttime)

        def _on_query_error(err_msg):
            if self._db_worker is not worker or self._db_worker_generation != worker_generation:
                return
            if not self.filters.is_current_request(request):
                return
            log.error("GuiSessionViewer DbWorker error: %s", err_msg)
            # The query failed after refreshStats returned: load again on the next show (#943).
            self.mark_stale()
            self.session_metrics = []
            self.times = []
            self.summary_label.clear()
            self.clearGraphData()
            # A failed query is not an empty population: the chips go too, since the
            # view they described was cleared (#1087).
            self.filters.mark_failed(request)
            self.filters.clear_applied()
            gui_empty_state.show_no_data(self, context="Session viewer", db=self.db, quiet=quiet)

        worker.finished.connect(_on_query_finished)
        worker.error.connect(_on_query_error)
        worker.start()

    def _invalidate_session_worker(self) -> None:
        """Prevent an obsolete async query from mutating the current view."""
        self._db_worker_generation += 1
        worker = self._db_worker
        if worker is not None:
            with contextlib.suppress(Exception):
                worker.finished.disconnect()
            with contextlib.suppress(Exception):
                worker.error.disconnect()

    def build_session_query(self, playerids, sitenos, games, currencies, limits, seats) -> str:
        q = self.sql.query["sessionStats"]
        start_date, end_date = self.filters.getDates()
        q = q.replace(
            "<datestest>",
            " BETWEEN '" + start_date + "' AND '" + end_date + "'",
        )

        gametest = ""
        for m in list(self.filters.display.items()):
            if m[0] == "Games" and m[1]:
                if len(games) > 0:
                    gametest = str(tuple(games))
                    gametest = gametest.replace("L", "")
                    gametest = gametest.replace(",)", ")")
                    gametest = gametest.replace("u'", "'")
                    gametest = f"AND gt.category in {gametest}"
                else:
                    gametest = "AND gt.category IS NULL"
        q = q.replace("<game_test>", gametest)

        limittest = self.filters.get_limits_where_clause(limits)
        q = q.replace("<limit_test>", limittest)

        if currencies:
            currencytest = str(tuple(currencies))
            currencytest = currencytest.replace(",)", ")")
            currencytest = currencytest.replace("u'", "'")
            currencytest = f"AND gt.currency in {currencytest}"
        else:
            currencytest = "AND 1=0"
        q = q.replace("<currency_test>", currencytest)

        if seats:
            q = q.replace(
                "<seats_test>",
                "AND h.seats BETWEEN " + str(seats["from"]) + " AND " + str(seats["to"]),
            )
        else:
            q = q.replace("<seats_test>", "AND h.seats BETWEEN 0 AND 100")

        nametest = str(tuple(playerids))
        nametest = nametest.replace("L", "")
        nametest = nametest.replace(",)", ")")
        q = q.replace("<player_test>", nametest)
        return q.replace("<ampersand_s>", "%s")

    def generateDatasets(self, playerids, sitenos, games, currencies, limits, seats):
        q = self.build_session_query(playerids, sitenos, games, currencies, limits, seats)
        self.db.cursor.execute(q)
        hands = self.db.cursor.fetchall()
        return self.process_session_hands(hands)

    def process_session_hands(self, hands: list):
        self.session_metrics = build_sessions(list(hands))
        self.times = [session.hand_ids for session in self.session_metrics]
        self.session_reviews = self._read_session_reviews()
        if not self.session_metrics:
            self.summary_label.setText("")
            return ([], [])

        summary = summarize_sessions(self.session_metrics)
        duration = self._format_duration(summary["duration_seconds"])
        summary_text = _(
            "Sessions: {sessions} · Hands: {hands} · Playing time: {duration} · Profit: {profit_bb} BB · bb/100: {bb100} · BB/hour: {bb_hour} · BB hands: {bb_hands}/{hands}"
        ).format(
            sessions=format_number(summary["sessions"], 0),
            hands=format_number(summary["hands"], 0),
            duration=duration,
            profit_bb=self._format_optional_number(summary["profit_bb"]),
            bb100=self._format_optional_number(summary["bb_per_100"]),
            bb_hour=self._format_optional_number(summary["bb_per_hour"]),
            bb_hands=format_number(summary["bb_hands"], 0),
        )
        if summary["currency"] is not None:
            summary_text += " · " + _("Profit: {profit} · Currency/hour: {hour}").format(
                profit=format_currency(summary["profit_minor"] / 100, summary["currency"], show_plus=True),
                hour=format_currency(summary["currency_per_hour"], summary["currency"], show_plus=True),
            )
        else:
            summary_text += " · " + _("Native-currency totals omitted (multiple currencies)")
        self.summary_label.setText(summary_text)

        results = []
        for session, review in zip(self.session_metrics, self.session_reviews, strict=True):
            start = format_datetime(datetime.fromtimestamp(session.start_timestamp))
            end = format_datetime(datetime.fromtimestamp(session.end_timestamp))
            currency = session.currency
            results.append(
                [
                    str(session.number),
                    format_number(session.hands, 0),
                    format_number(session.bb_hands, 0),
                    start,
                    end,
                    self._format_duration(session.duration_seconds),
                    format_number(session.hands * 3600 / session.duration_seconds, 0),
                    format_currency(session.profit_minor / 100, currency, show_plus=True),
                    self._format_optional_number(session.profit_bb),
                    self._format_optional_number(session.bb_per_100),
                    format_currency(session.all_in_ev_minor / 100, currency, show_plus=True),
                    self._format_optional_number(session.all_in_ev_bb),
                    self._format_optional_number(session.ev_bb_per_100),
                    format_currency(session.ev_difference_minor / 100, currency, show_plus=True),
                    format_currency(session.peak_minor / 100, currency, show_plus=True),
                    format_currency(session.low_minor / 100, currency, show_plus=True),
                    format_currency(session.max_drawdown_minor / 100, currency),
                    self._format_optional_number(session.bb_per_hour),
                    format_currency(session.currency_per_hour or 0, currency, show_plus=True),
                    format_number(len(review.favorites), 0),
                    format_number(len(review.to_review), 0),
                ]
            )
        quotes = build_session_graph_quotes(self.session_metrics)
        return (results, quotes)

    def _read_session_reviews(self) -> list[SessionReview]:
        """The favorites of each session; a failed read leaves zeros rather than hiding the sessions."""
        try:
            return session_reviews(HandBookmarkRepository(self.db), self.times)
        except Exception:  # intentional broad catch: the review columns are secondary to the session table
            log.exception("Could not read the favorite hands of the sessions")
            return [SessionReview() for _session in self.times]

    @staticmethod
    def _format_duration(seconds: int) -> str:
        minutes = max(1, seconds // 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return _("{hours}h {minutes}m").format(hours=hours, minutes=minutes)
        return _("{minutes}m").format(minutes=minutes)

    @staticmethod
    def _format_optional_number(value: float | None) -> str:
        return format_number(value, show_plus=True) if value is not None else "—"

    def clearGraphData(self) -> None:
        with contextlib.suppress(Exception):
            if self.plot_widget is not None:
                self.report_layout.set_results(None)
                self.plot_widget.setParent(None)
                self.plot_widget = None

    def generateGraph(self, quotes, _currencies: list[str] | None = None) -> None:
        self.clearGraphData()
        sitenos = []
        playerids = []

        sites = self.filters.getSites()
        heroes = self.filters.getHeroes()
        siteids = self.filters.getSiteIds()
        limits = self.filters.getLimits()

        log.debug(
            "GuiSessionViewer.generateGraph called. quotes count: %d, sites: %s, heroes: %s", len(quotes), sites, heroes
        )

        names = ""

        # Every alias of the hero selected, or every player of a hero profile (#434):
        # see Filters.get_selected_players.
        for site, pid in self.filters.get_selected_players():
            playerids.append(pid)
            pname = self.db.get_player_name_by_id(pid) or str(pid)
            names = names + "\n" + pname + " on " + site

            actual_site_id = self.db.get_player_site_id(pid)
            if actual_site_id is not None:
                sitenos.append(actual_site_id)
                log.debug(
                    "GuiSessionViewer.generateGraph: Using resolved actual siteId %s for hero '%s'",
                    actual_site_id,
                    pname,
                )
            else:
                sitenos.append(siteids[site])

        log.debug("GuiSessionViewer.generateGraph resolved sitenos: %s, playerids: %s", sitenos, playerids)

        if not sitenos:
            log.warning("GuiSessionViewer.generateGraph: No sites selected")
            self.db.rollback()
            return

        if not playerids:
            log.warning("GuiSessionViewer.generateGraph: No player ids found")
            self.db.rollback()
            return

        if not limits:
            log.warning("GuiSessionViewer.generateGraph: No limits found")
            self.db.rollback()
            return

        bg = self.colors["background"]
        fg = self.colors["foreground"]
        grid = self.colors["grid"]
        gain = self.colors.get("line_up", "#22c55e")
        loss = self.colors.get("line_down", "#ef4444")

        session_ids = np.array([float(q[0]) for q in quotes])
        opens = np.array([float(q[1]) for q in quotes])
        closes = np.array([float(q[2]) for q in quotes])
        highs = np.array([float(q[3]) for q in quotes])
        lows = np.array([float(q[4]) for q in quotes])
        profits = closes - opens
        session_colors = [gain if value >= 0 else loss if np.isfinite(value) else grid for value in profits]

        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground(bg)
        self.plot_widget.showGrid(x=True, y=True, alpha=0.3)

        valid_profits = profits[np.isfinite(profits)]
        total = float(valid_profits.sum()) if len(valid_profits) else 0.0
        excluded_sessions = sum(session.bb_hands < session.hands for session in self.session_metrics)
        excluded_note = f" · {excluded_sessions} sessions with incomplete BB data omitted" if excluded_sessions else ""
        self.plot_widget.setTitle(
            f"<span style='color:{fg}; font-size:11pt; font-weight:bold;'>Session results: {format_number(total, show_plus=True)} BB{excluded_note}{names}</span>"
        )
        self.plot_widget.setLabel("bottom", _("Session"), **{"color": fg, "font-size": "9pt"})
        self.plot_widget.setLabel("left", _("Cumulative result (BB)"), **{"color": fg, "font-size": "9pt"})
        # At the application text size, now and after every size change (#946).
        text_scale.scale_plot(self.plot_widget)

        axis_pen = pg.mkPen(color=grid, width=1)
        self.plot_widget.getAxis("left").setPen(axis_pen)
        self.plot_widget.getAxis("bottom").setPen(axis_pen)
        self.plot_widget.getAxis("left").setTextPen(pg.mkPen(color=fg))
        self.plot_widget.getAxis("bottom").setTextPen(pg.mkPen(color=fg))

        self.plot_widget.addLine(y=0, pen=pg.mkPen(color=grid, width=1, style=Qt.PenStyle.DashLine))

        for sid, start, end, low, high, color in zip(
            session_ids, opens, closes, lows, highs, session_colors, strict=False
        ):
            if not np.isfinite(end):
                continue
            self.plot_widget.plot([sid, sid], [low, high], pen=pg.mkPen(color=color, width=1.5))
            self.plot_widget.plot([sid, sid], [start, end], pen=pg.mkPen(color=color, width=4.0))

        valid = np.isfinite(closes)
        self.plot_widget.plot(
            session_ids[valid],
            closes[valid],
            pen=None,
            symbol="o",
            symbolSize=6,
            symbolBrush=pg.mkBrush(color=gain),
        )

        ticks = [(sid, str(int(sid))) for sid in session_ids]
        self.plot_widget.getAxis("bottom").setTicks([ticks])

        # The stretch, not the bar, takes whatever height is left over (#1084).
        self.report_layout.set_results(self.plot_widget)

    def addTable(self, frame, results) -> None:
        colxalign, colheading = list(range(2))

        self.liststore = QStandardItemModel(0, len(self.columns))
        self.liststore.setHorizontalHeaderLabels(
            [column[colheading] for column in self.columns],
        )
        numeric_values = []
        for session, review in zip(self.session_metrics, self.session_reviews, strict=True):
            numeric_values.append(
                [
                    session.number,
                    session.hands,
                    session.bb_hands,
                    session.start_timestamp,
                    session.end_timestamp,
                    session.duration_seconds,
                    session.hands * 3600 / session.duration_seconds,
                    session.profit_minor,
                    session.profit_bb if session.profit_bb is not None else float("-inf"),
                    session.bb_per_100 if session.bb_per_100 is not None else float("-inf"),
                    session.all_in_ev_minor,
                    session.all_in_ev_bb if session.all_in_ev_bb is not None else float("-inf"),
                    session.ev_bb_per_100 if session.ev_bb_per_100 is not None else float("-inf"),
                    session.ev_difference_minor,
                    session.peak_minor,
                    session.low_minor,
                    session.max_drawdown_minor,
                    session.bb_per_hour if session.bb_per_hour is not None else float("-inf"),
                    session.currency_per_hour if session.currency_per_hour is not None else float("-inf"),
                    len(review.favorites),
                    len(review.to_review),
                ]
            )
        for row_index, row in enumerate(results):
            listrow = [QStandardItem(str(r)) for r in row]
            for item in listrow:
                item.setEditable(False)
            for item, value in zip(listrow, numeric_values[row_index], strict=True):
                item.setData(value, Qt.ItemDataRole.UserRole)
            self.liststore.appendRow(listrow)

        self.view = QTableView()
        proxy = QSortFilterProxyModel(self.view)
        proxy.setSourceModel(self.liststore)
        proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self.view.setModel(proxy)
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        install_table_export(self.view)
        self.view.verticalHeader().hide()
        self.view.setSelectionBehavior(QTableView.SelectRows)
        frame.layout().addWidget(self.view)
        self.view.doubleClicked.connect(self.row_activated)

    def _drill_down_ids(self, row: int, column: int) -> list[int]:
        """The hands a double-click opens: the favorites or the to-review ones of that session, else all of it."""
        names = [name for _width, name in self.columns]
        review = self.session_reviews[row] if row < len(self.session_reviews) else SessionReview()
        if column == names.index("Favorites"):
            return list(review.favorites)
        if column == names.index("To review"):
            return list(review.to_review)
        return list(self.times[row])

    def row_activated(self, index) -> None:
        model = self.view.model() if self.view is not None else None
        source_index = model.mapToSource(index) if isinstance(model, QSortFilterProxyModel) else index
        row = source_index.row()
        if 0 <= row < len(self.times):
            replayer = None
            for tabobject in self.owner.threads:
                if isinstance(tabobject, GuiHandViewer.GuiHandViewer):
                    replayer = tabobject
                    self.owner.tab_hand_viewer(None)
                    break
            if replayer is None:
                self.owner.tab_hand_viewer(None)
                for tabobject in self.owner.threads:
                    if isinstance(tabobject, GuiHandViewer.GuiHandViewer):
                        replayer = tabobject
                        break
            if replayer is None:
                return
            handids = self._drill_down_ids(row, source_index.column())
            if not handids:
                return
            log.debug(f"handids: {handids}")

            replayer.reload_hands(handids, external_hand_selection=True)


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    # Launch the session viewer GUI like the original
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
        "line_showdown": "b",
        "line_nonshowdown": "m",
        "line_ev": "orange",
        "line_hands": "c",
    }

    i = GuiSessionViewer(config, sql, None, None, colors)
    main_window = QMainWindow()
    main_window.setCentralWidget(i)
    main_window.show()
    main_window.resize(1400, 800)
    app.exec()
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
