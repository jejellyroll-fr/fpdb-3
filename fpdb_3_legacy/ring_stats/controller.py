"""controller.py

Le contrôleur du package ring_stats.
Gère l'extraction asynchrone des données de la base de données, la construction
des QStandardItemModels conformes à l'ancien comportement, et le calcul
des statistiques pour le tableau de bord, les positions et les cartes.
"""

from __future__ import annotations

import contextlib
import os
import sys
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QStandardItem, QStandardItemModel

from fpdb_3_legacy import Card, gui_empty_state
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.ring_stats.base import DbWorker
from fpdb_3_legacy.ring_stats.money import add_by_currency, single_currency
from fpdb_3_legacy.ring_stats.styles import get_theme_palette

log = get_logger("ring_stats_controller")

def debug_log(msg: str) -> None:
    """Route detailed diagnostics through the configured logger."""
    log.debug(msg)


def running_under_test() -> bool:
    """True while a test runner is driving this process.

    ``"unittest" in sys.modules`` used to be half of this test, and it was
    wrong in production in the worst possible way. ``fpdb_3_legacy.interlocks``
    imported ``doctest`` at module scope, ``doctest`` imports ``unittest``, and
    ``fpdb.pyw`` imports ``interlocks`` while starting up -- so every real run
    of the GUI looked like a test run. Ring Player Stats therefore ran all four
    of its queries and built every model on the GUI thread, which is exactly
    what the DbWorker threads exist to avoid, and the asynchronous path only
    ever ran where nobody was looking.

    Nothing in the application imports pytest, and ``PYTEST_CURRENT_TEST`` is
    set by pytest for the duration of a test, so both signals mean what they
    say.
    """
    return "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ

colalias, colheading, colshowsumm, colshowposn, colformat, coltype, colxalign = (
    0, 1, 2, 3, 4, 5, 6
)
ranks = {
    "x": 0, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9,
    "T": 10, "J": 11, "Q": 12, "K": 13, "A": 14
}
fast_names = {
    "PokerStars": "Zoom", "PokerStars.COM": "Zoom", "PokerStars.FR": "Zoom",
    "PokerStars.IT": "Zoom", "PokerStars.ES": "Zoom", "PokerStars.PT": "Zoom",
    "PokerStars.EU": "Zoom", "Bovada": "Zone", "PacificPoker": "Snap",
    "Winamax": "Go Fast"
}
_WINNINGS_ALIASES = frozenset({"net", "bbper100", "profitperhand", "evbb100", "bb100", "profit100"})
_MAX_DETAIL_ROWS = 500
# startcards numbers two-card hands from 1 to 169 in these games only; other games
# reuse the numbers, and 170 stands for unknown cards.
_TWO_CARD_HANDS = "gt.category in ('holdem', '6_holdem', 'fusion') and hp.startcards between 1 and 169"
# The columns the dialog's hand filters may name.
_DETAIL_FILTER_COLUMNS = (
    "gt.maxSeats",
    "h.playersVpi",
    "h.playersAtStreet1",
    "h.playersAtStreet2",
    "h.playersAtStreet3",
    "h.playersAtStreet4",
    "h.playersAtShowdown",
    "h.street0Raises",
    "h.street1Raises",
    "h.street2Raises",
    "h.street3Raises",
    "h.street4Raises",
)


def detail_filter_sql(detail_filters, cards_filters) -> str:
    """The WHERE clauses of the "Filters" dialog, on the aliases h, hp and gt.

    ``detail_filters`` holds (column, lowest, highest) triples, all of which must
    hold. ``cards_filters`` holds ``Card.DATABASE_FILTERS`` conditions, any of
    which may hold. Anything else raises ``ValueError``: the result goes into the
    query text.
    """
    clauses = []
    for column, low, high in detail_filters:
        known = _DETAIL_FILTER_COLUMNS[_DETAIL_FILTER_COLUMNS.index(column)]
        clauses.append(" ".join(("and", known, "between", str(int(low)), "and", str(int(high)))))
    if cards_filters:
        known_cards = list(Card.DATABASE_FILTERS.values())
        any_of = " or ".join(known_cards[known_cards.index(condition)] for condition in cards_filters)
        clauses.append(" ".join(("and", _TWO_CARD_HANDS, "and (", any_of, ")")))
    return "".join(" " + clause + " " for clause in clauses)


# Textes d'aide pour les infobulles des colonnes
onlinehelp = {
    "Game": _("Game type (Hold'em, Omaha, etc.)"),
    "Hand": _("Starting cards (Hole cards)"),
    "Posn": _("Position at the table"),
    "Name": _("Player name"),
    "Hds": _("Number of hands played"),
    "Seats": _("Number of seats at the table"),
    "VPIP": _("Voluntarily put money in pot preflop"),
    "PFR": _("Preflop raise"),
    "PF3": _("% Preflop 3-bet"),
    "Flop3B": _("% Flop 3-bet"),
    "Turn3B": _("% Turn 3-bet"),
    "Rivr3B": _("% River 3-bet"),
    "Flop4B": _("% Flop 4-bet"),
    "Turn4B": _("% Turn 4-bet"),
    "Rivr4B": _("% River 4-bet"),
    "FOpen": _("% Flop open bet"),
    "TOpen": _("% Turn open bet"),
    "ROpen": _("% River open bet"),
    "PF4": _("% Preflop 4-bet"),
    "PFF3": _("% Fold to preflop 3-bet"),
    "PFF4": _("% Fold to preflop 4-bet"),
    "AggFac": _("Postflop aggression factor"),
    "AggFreq": _("Postflop aggression frequency"),
    "ContBet": _("% Continuation Bet"),
    "RFI": _("% Raise First In"),
    "RST": _("% Re-steal"),
    "Steals": _("% Steal attempt"),
    "SucSt": _("% Steal success"),
    "fSB": _("% Small Blind fold to steal"),
    "fBB": _("% Big Blind fold to steal"),
    "CARpre": _("% Call Raise preflop"),
    "Saw_F": _("% Flops seen"),
    "SawSD": _("% Showdowns seen"),
    "WtSDwsF": _("% Went to showdown after seeing flop"),
    "W$wsF": _("% Won money after seeing flop"),
    "W$SD": _("% Won money at showdown"),
    "FlAFq": _("Flop aggression frequency"),
    "TuAFq": _("Turn aggression frequency"),
    "RvAFq": _("River aggression frequency"),
    "Net($)": _("Total net profit"),
    "All-in EV($)": _("Net profit adjusted for all-in equity; uncalculated hands retain realized results"),
    "EV bb/100": _("All-in EV in big blinds per 100 hands"),
    "Net − EV($)": _("Realized net profit minus all-in EV; positive means results ran above all-in equity"),
    "EV hands": _("All-in hands for which equity was successfully calculated (new imports only)"),
    "EV eligible": _("Player-hands marked all-in or included in a successful all-in equity calculation"),
    "EV coverage %": _("Successful all-in equity calculations divided by all-in or successfully evaluated player-hands (new imports only)"),
    "bb/100": _("Big Blinds won per 100 hands"),
    "Profit/Hnd": _("Profit per hand"),
    "Rake($)": _("Rake paid"),
    "bbxr/100": _("Big Blinds won per 100 hands excluding rake"),
    "ProfitHndXR": _("Profit per hand excluding rake"),
    "Variance / hand²": _("Variance of per-hand net results, in squared currency units"),
    "Std Dev / hand": _("Standard deviation of per-hand net results in the selected currency; this is not session volatility")
}


class RingStatsController(QObject):
    """Contrôleur centralisant l'accès aux données et leur formatage."""

    # Signaux pour communiquer avec les fenêtres de visualisation
    summary_model_ready = Signal(QStandardItemModel)
    hand_model_ready = Signal(QStandardItemModel)
    dashboard_data_ready = Signal(dict, object)
    position_data_ready = Signal(dict)
    # This refresh queries no hand report: the one on screen is another selection's.
    hands_skipped = Signal()
    # Carries a NoDataReason value so the view can explain *why* it is empty.
    no_data_found = Signal(str)

    def __init__(self, db, config, sql, *, async_mode: bool | None = None) -> None:
        super().__init__()
        self.db = db
        self.cursor = db.cursor
        self.conf = config
        self.sql = sql
        self.columns = config.get_gui_cash_stat_params()
        self._workers: list[DbWorker] = []
        # The "Filters" dialog's clauses for the refresh in progress.
        self._detail_sql = ""

        # Synchronous only under a test runner, so a test can assert on results
        # without pumping the event loop. Passing async_mode explicitly wins.
        self.async_mode = not running_under_test() if async_mode is None else async_mode

        self._last_summary_stats: dict[str, Any] | None = None
        self._last_profit_data: tuple[Any, Any, Any, Any, Any] | None = None

        # Bumped by every refresh_all. A result carrying an older number belongs
        # to filters the user has already replaced: see is_current_result.
        self._generation = 0

    def shutdown_workers(self) -> None:
        """Stop all DbWorker threads started by this controller.

        Called when the host tab is closed or refreshed. Disconnecting the
        signals is what actually protects the UI: a worker that finishes after
        its tab is gone then has nobody to deliver results to.

        It does not terminate the thread, for the reason ``ModernStatsWidget``
        already documents -- ``QThread.terminate`` kills the thread wherever it
        happens to be, including inside ``Database.worker_connection``, which
        holds a semaphore permit from a pool of four shared by every tab. Four
        such kills and the next query waits for a permit that will never be
        released. The queries here are bounded, so letting one finish and be
        ignored costs a fraction of a second.
        """
        for worker in self._workers:
            if worker.isRunning():
                with contextlib.suppress(TypeError, RuntimeError):
                    worker.finished.disconnect()
                with contextlib.suppress(TypeError, RuntimeError):
                    worker.error.disconnect()
        self._workers = []

    def is_current_result(self) -> bool:
        """False when this result belongs to a refresh the user has replaced.

        Disconnecting a superseded worker's signals is not enough on its own.
        ``shutdown_workers`` only reaches workers that are still running, and a
        query that came back quickly is neither running nor still in the list --
        its callback is simply sitting in the GUI thread's event queue, and it
        is delivered after the next refresh has already started.

        The visible half of that is a table filled from the previous filters.
        The quiet half is worse: ``_check_and_emit_dashboard`` emits as soon as
        it holds both a summary and a profit series, so a stale one arriving
        beside a fresh one produces a single dashboard describing two different
        filter sets, with nothing on screen to say so.

        A worker carrying no generation at all is treated as current: the
        callbacks are called directly in tests, where there is no sender to ask.
        """
        generation = getattr(self.sender(), "generation", None)
        return generation is None or generation == self._generation

    def refresh_all(self, filter_widget, *, detail_filters=(), cards_filters=()) -> None:
        """Lance l'ensemble des requêtes asynchrones en fonction des filtres appliqués."""
        debug_log("refresh_all called!")
        self.shutdown_workers()
        self._generation += 1
        self._detail_sql = detail_filter_sql(detail_filters, cards_filters)
        # 1. Extraction des filtres
        sites = filter_widget.getSites()
        heroes = filter_widget.getHeroes()
        siteids = filter_widget.getSiteIds()
        limits = filter_widget.getLimits()
        seats = filter_widget.getSeats()
        groups = filter_widget.getGroups()
        dates = filter_widget.getDates()
        games = filter_widget.getGames()
        currencies = filter_widget.getCurrencies()
        num_hands = filter_widget.getNumHands()

        debug_log(f"Filters: sites={sites}, heroes={heroes}, limits={limits}, seats={seats}, groups={groups}, dates={dates}, games={games}, currencies={currencies}")

        # Reset states
        self._last_summary_stats = None
        self._last_profit_data = None

        # Résolution des ids de joueurs et sites
        sitenos = []
        playerids = []
        # Every alias of the hero selected, or every player of a hero profile (#434):
        # see Filters.get_selected_players.
        for site, pid in filter_widget.get_selected_players():
            playerids.append(pid)
            actual_site_id = self.db.get_player_site_id(pid)
            if actual_site_id is not None:
                sitenos.append(actual_site_id)
            else:
                sitenos.append(siteids[site])

        debug_log(f"Resolved playerids: {playerids}, sitenos: {sitenos}")

        missing = gui_empty_state.missing_filter_reason(sites=sites, playerids=playerids, limits=limits)
        if missing is not None:
            # Report which filter is empty instead of returning silently: the
            # tab used to keep its previous content with no explanation.
            debug_log(f"Filtres incomplets ou invalides: {missing.value}")
            self.no_data_found.emit(missing.value)
            return

        # Paramètres pour affiner les requêtes
        filter_params = (filter_widget, playerids, sitenos, limits, seats, groups, dates, games, currencies, num_hands)

        import logging
        import time
        log = logging.getLogger("controller")

        t0 = time.time()
        # 2. Lancer la requête pour le tableau résumé (summary grid)
        sql_summary = self._get_refined_sql("playerDetailedStats", False, *filter_params)
        t1 = time.time()
        log.warning(f"[PERF] controller sql_summary generation: {t1-t0:.3f}s")
        self._run_query("summary", sql_summary, self._on_summary_query_finished)

        # 3. Lancer la requête pour le détail des mains (hand detailed stats)
        if "allplayers" not in groups:
            sql_hands = self._get_refined_sql("playerDetailedStats", True, *filter_params)
            t2 = time.time()
            log.warning(f"[PERF] controller sql_hands generation: {t2-t1:.3f}s")
            self._run_query("hands", sql_hands, self._on_hands_query_finished)
        else:
            self.hands_skipped.emit()
            t2 = time.time()

        # 4. Lancer la requête spécifique pour le Poker Table (Heatmap de position)
        sql_positions = self._get_refined_sql("playerDetailedStats", False, *filter_params, force_position=True)
        t3 = time.time()
        log.warning(f"[PERF] controller sql_positions generation: {t3-t2:.3f}s")
        self._run_query("positions", sql_positions, self._on_positions_query_finished)

        # 5. Lancer la requête chronologique de profit
        sql_profit = self._get_refined_sql_profit(playerids, sitenos, limits, dates, games, currencies, filter_widget)
        t4 = time.time()
        log.warning(f"[PERF] controller sql_profit generation: {t4-t3:.3f}s. Total queries dispatch: {t4-t0:.3f}s")
        self._run_query("profit", sql_profit, self._on_profit_query_finished)

        # The player and site lookups above ran on the tab's own connection, and
        # a read opens a transaction like anything else. The workers use their
        # own pooled connections, so ending this one now leaves nothing of this
        # refresh holding a lock (#271).
        self.db.rollback()

    def _run_query(self, query_name: str, sql: str, callback) -> None:
        """Lance une requête asynchrone à l'aide d'un DbWorker (ou synchrone en test)."""
        debug_log(f"_run_query: name={query_name}, async_mode={self.async_mode}")
        debug_log(f"SQL for {query_name}:\n{sql}")
        # Nettoyer les anciens workers
        self._workers = [w for w in self._workers if not w.isFinished()]

        worker = DbWorker(self.db, query_name, sql)
        # Read back through sender() by is_current_result. Carried on the worker
        # rather than added to the signal so DbWorker stays the same object the
        # other stats widgets connect to.
        worker.generation = self._generation
        worker.finished.connect(callback)

        def on_error(err):
            log.error(f"DbWorker error for {query_name}: {err}")
            debug_log(f"DbWorker error for {query_name}: {err}")

        worker.error.connect(on_error)
        self._workers.append(worker)

        if self.async_mode:
            worker.start()
        else:
            worker.run()

    def _on_summary_query_finished(self, name: str, result: list, colnames: list) -> None:
        """Callback appelé lorsque la requête récapitulative est terminée."""
        if not self.is_current_result():
            debug_log("_on_summary_query_finished: result of a superseded refresh, discarded")
            return

        debug_log(f"_on_summary_query_finished: returned {len(result) if result else 0} rows")
        if not result:
            self._last_summary_stats = {}
            self._last_profit_data = ([], [], [], [], [])
            self.no_data_found.emit(gui_empty_state.NoDataReason.NO_ROWS.value)
            return

        # Créer le modèle standard de données
        colshow = colshowposn if "posn" in self._last_groups else colshowsumm
        cols_to_show = [x for x in self.columns if x[colshow]]

        model = QStandardItemModel(0, len(cols_to_show))
        for col, column in enumerate(cols_to_show):
            header_item = QStandardItem(column[colheading])
            header_item.setData(column[colalias], Qt.ItemDataRole.UserRole + 10)
            model.setHorizontalHeaderItem(col, header_item)
        model.setSortRole(Qt.ItemDataRole.UserRole)

        # Remplir le modèle
        self._populate_model(model, result, colnames, cols_to_show, holecards=False)
        self.summary_model_ready.emit(model)

        # Calculer le global VPIP, PFR, hands, net pour le Tableau de Bord
        self._last_summary_stats = self._calculate_dashboard_kpis(result, colnames)
        self._check_and_emit_dashboard()

    def _on_profit_query_finished(self, name: str, result: list, colnames: list) -> None:
        """Callback appelé lorsque la requête chronologique de profit est terminée."""
        if not self.is_current_result():
            debug_log("_on_profit_query_finished: result of a superseded refresh, discarded")
            return

        debug_log(f"_on_profit_query_finished: returned {len(result) if result else 0} rows")
        import numpy as np

        if not result:
            self._last_profit_data = ([], [], [], [], [])
            self._check_and_emit_dashboard()
            return

        try:
            green = np.array([0.0, *[float(x[1]) for x in result]])
            blue = np.array([0.0, *[float(x[1]) if x[2] else 0.0 for x in result]])
            red = np.array([0.0, *[float(x[1]) if not x[2] else 0.0 for x in result]])
            orange = np.array([0.0, *[float(x[3]) if x[3] is not None else 0.0 for x in result]])
            splash = np.array([0.0, *[float(x[4]) if x[4] is not None else 0.0 for x in result]])

            greenline = green.cumsum() / 100.0
            blueline = blue.cumsum() / 100.0
            redline = red.cumsum() / 100.0
            orangeline = orange.cumsum() / 100.0
            nosplashline = (green - splash).cumsum() / 100.0

            self._last_profit_data = (greenline, blueline, redline, orangeline, nosplashline)
        except Exception as e:
            log.error(f"Error processing profit data: {e}")
            self._last_profit_data = ([], [], [], [], [])

        self._check_and_emit_dashboard()

    def _check_and_emit_dashboard(self) -> None:
        if self._last_summary_stats is None or self._last_profit_data is None:
            return
        # The profit query reads fewer filters than the summary (not the seats):
        # with no hand in the summary, its curve is not drawn.
        profits = self._last_profit_data if self._last_summary_stats else ([], [], [], [], [])
        self.dashboard_data_ready.emit(self._last_summary_stats, profits)

    def _on_hands_query_finished(self, name: str, result: list, colnames: list) -> None:
        """Callback appelé lorsque la requête détaillée par main est terminée."""
        if not self.is_current_result():
            debug_log("_on_hands_query_finished: result of a superseded refresh, discarded")
            return

        debug_log(f"_on_hands_query_finished: returned {len(result) if result else 0} rows")
        if not result:
            return

        colshow = colshowposn if "posn" in self._last_groups else colshowsumm
        cols_to_show = [x for x in self.columns if x[colshow]]

        model = QStandardItemModel(0, len(cols_to_show))
        for col, column in enumerate(cols_to_show):
            alias = column[colalias]
            if alias == "game":
                heading = next(x for x in self.columns if x[colalias] == "hand")[colheading]
                actual_alias = "hand"
            else:
                heading = column[colheading]
                actual_alias = alias
            header_item = QStandardItem(heading)
            header_item.setData(actual_alias, Qt.ItemDataRole.UserRole + 10)
            model.setHorizontalHeaderItem(col, header_item)
        model.setSortRole(Qt.ItemDataRole.UserRole)

        # Attacher les catégories de jeu actives au modèle pour détection
        categories = set()
        cat_idx = colnames.index("category") if "category" in colnames else -1
        if cat_idx != -1:
            for row in result:
                if row[cat_idx]:
                    categories.add(str(row[cat_idx]))
        model.setProperty("categories", list(categories))
        # The starting-hand grid adds up every row, including those the table leaves out.
        model.setProperty("hand_rows", self._hand_rows(result, colnames))

        # Limiter le nombre de lignes à charger dans la table détail pour préserver la réactivité
        rows_to_load = result
        if len(result) > _MAX_DETAIL_ROWS:
            rows_to_load = result[:_MAX_DETAIL_ROWS]

        self._populate_model(model, rows_to_load, colnames, cols_to_show, holecards=True)
        self.hand_model_ready.emit(model)

    @staticmethod
    def _hand_rows(result: list, colnames: list) -> list[dict[str, Any]]:
        """The starting hand, hand count, net and VPIP of each row of the hand report."""
        columns = {name: index for index, name in enumerate(colnames)}

        def number(row: Any, name: str) -> float | None:
            value = row[columns[name]] if name in columns else None
            return None if value is None or value == -999 else float(value)

        return [
            {
                "hand": Card.decodeStartHandValue(row[columns["category"]], row[columns["hgametypeid"]]),
                "n": number(row, "n"),
                "net": number(row, "net"),
                "vpip": number(row, "vpip"),
                "currency": str(row[columns["currency"]] or "") if "currency" in columns else "",
            }
            for row in result
        ]

    def _on_positions_query_finished(self, name: str, result: list, colnames: list) -> None:
        """Callback pour l'affichage de la table de poker positionnelle."""
        if not self.is_current_result():
            debug_log("_on_positions_query_finished: result of a superseded refresh, discarded")
            return

        position_stats = self._aggregate_positions(result, colnames)

        debug_log(f"_on_positions_query_finished: resolved {len(position_stats)} positions: {list(position_stats.keys())}")
        self.position_data_ready.emit(position_stats)

    @staticmethod
    def _aggregate_positions(result: list, colnames: list) -> dict[str, dict[str, Any]]:
        """One entry per position, whatever the rows the query split it into.

        The query groups by position *and* by game and stake, so a position played at two
        tables comes back as two rows -- and the blinds and button come back under several
        codes (``B``, ``9``, ``8`` are all the big blind). Each row used to replace the one
        before it under the same label, which dropped every row but the last. VPIP and PFR
        are weighted by hands; the net is kept per currency, never added across them.
        """
        def column(name: str) -> int:
            return colnames.index(name) if name in colnames else -1

        vpip_idx, pfr_idx, net_idx = column("vpip"), column("pfr"), column("net")
        currency_idx, pos_idx, hands_idx = column("currency"), column("plposition"), column("n")
        if pos_idx == -1:
            return {}

        def percent(row: Any, idx: int) -> float:
            return float(row[idx]) if idx != -1 and row[idx] is not None and row[idx] != -999 else 0.0

        totals: dict[str, dict[str, Any]] = {}
        for row in result:
            db_pos = str(row[pos_idx])
            # Laisser la vue mapper les chiffres de sièges de manière dynamique,
            # mais uniformiser les blinds et le bouton.
            pos_label = {"S": "SB", "B": "BB", "9": "BB", "8": "BB", "0": "Btn"}.get(db_pos, db_pos)
            hands = int(row[hands_idx]) if hands_idx != -1 and row[hands_idx] is not None else 1
            entry = totals.setdefault(pos_label, {"n": 0, "vpip_sum": 0.0, "pfr_sum": 0.0, "net_by_currency": {}})
            entry["n"] += hands
            entry["vpip_sum"] += percent(row, vpip_idx) * hands
            entry["pfr_sum"] += percent(row, pfr_idx) * hands
            if net_idx != -1:
                add_by_currency(entry["net_by_currency"], row[currency_idx] if currency_idx != -1 else None, row[net_idx])

        position_stats: dict[str, dict[str, Any]] = {}
        for label, entry in totals.items():
            hands = entry["n"]
            by_currency = entry["net_by_currency"]
            currency = single_currency(by_currency)
            position_stats[label] = {
                "n": hands,
                "vpip": entry["vpip_sum"] / hands if hands else 0.0,
                "pfr": entry["pfr_sum"] / hands if hands else 0.0,
                # A single total only where it means something: one currency.
                "net": by_currency[currency] if currency is not None else None,
                "currency": currency or "",
                "net_by_currency": by_currency,
            }
        return position_stats

    def _populate_model(self, model: QStandardItemModel, result: list, colnames: list, cols_to_show: list, holecards: bool) -> None:
        """Remplit le QStandardItemModel en conservant le formatage et les tooltips d'origine."""
        hgametypeid_idx = colnames.index("hgametypeid") if "hgametypeid" in colnames else -1
        c_palette = get_theme_palette()
        color_up = QColor(c_palette.get("graph_up", "#48bb78"))
        color_down = QColor(c_palette.get("graph_down", "#f56565"))
        color_neutral = QColor(c_palette.get("text", "#edf2f7"))

        model.blockSignals(True)
        try:
            for sqlrow in range(len(result)):
                treerow: list[QStandardItem] = []
                for col, column in enumerate(cols_to_show):
                    value = None
                    sortValue = -1e9

                    if column[colalias] in colnames:
                        value = result[sqlrow][colnames.index(column[colalias])]
                        if column[colalias] == "plposition":
                            if value == "B":
                                value = "BB"
                            elif value == "S":
                                value = "SB"
                            elif value == "0":
                                value = "Btn"
                    elif column[colalias] == "game":
                        if holecards:
                            cat_idx = colnames.index("category")
                            value = Card.decodeStartHandValue(result[sqlrow][cat_idx], result[sqlrow][hgametypeid_idx])
                        else:
                            # Formatage d'une ligne de limite de jeu
                            minbb = result[sqlrow][colnames.index("minbigblind")]
                            maxbb = result[sqlrow][colnames.index("maxbigblind")]
                            value = (
                                result[sqlrow][colnames.index("limittype")] + " " +
                                result[sqlrow][colnames.index("category")].title() + " " +
                                result[sqlrow][colnames.index("name")] + " " +
                                result[sqlrow][colnames.index("currency")] + " "
                            )
                            if 100 * int(minbb // 100.0) != minbb:
                                value += f"{minbb // 100.0:.2f}"
                            else:
                                value += f"{minbb // 100.0:.0f}"
                            if minbb != maxbb:
                                if 100 * int(maxbb // 100.0) != maxbb:
                                    value += f" - {maxbb // 100.0:.2f}"
                                else:
                                    value += f" - {maxbb // 100.0:.0f}"
                            ante = result[sqlrow][colnames.index("ante")]
                            if ante > 0:
                                value += f" ante: {ante // 100.0:.2f}"
                            if result[sqlrow][colnames.index("fast")] == 1:
                                value += " " + fast_names.get(result[sqlrow][colnames.index("name")], "Fast")

                    # Valeur par défaut
                    item = QStandardItem("")
                    if value is not None and value != -999:
                        item = QStandardItem(column[colformat] % value)

                        # Déterminer la valeur de tri (sortValue)
                        if column[colalias] == "game" and holecards:
                            cat_idx = colnames.index("category")
                            if result[sqlrow][cat_idx] == "holdem":
                                sortValue = (
                                    1000 * ranks.get(value[0], 0) +
                                    10 * ranks.get(value[1], 0) +
                                    (1 if len(value) == 3 and value[2] == "s" else 0)
                                )
                            else:
                                sortValue = -1
                        elif column[colalias] in ("game", "pname"):
                            sortValue = value
                        elif column[colalias] == "plposition":
                            order_list = ["BB", "SB", "Btn", "1", "2", "3", "4", "5", "6", "7"]
                            sortValue = order_list.index(value) if value in order_list else 99
                        else:
                            sortValue = float(value)

                    item.setData(sortValue, Qt.ItemDataRole.UserRole)
                    item.setEditable(False)

                    # Appliquer la couleur vert/rouge sur les profits
                    if column[colalias] in _WINNINGS_ALIASES and value is not None and value != -999:
                        try:
                            v = float(value)
                            item.setForeground(QBrush(color_up if v > 0 else color_down if v < 0 else color_neutral))
                        except (TypeError, ValueError):
                            pass

                    # Alignements des cellules (à droite sauf pour la colonne 0)
                    if col != 0:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

                    # Tooltip d'aide en survol
                    if column[colalias] != "game" and len(treerow) > 0:
                        desc_heading = column[colheading]
                        help_text = onlinehelp.get(desc_heading, desc_heading)
                        item.setToolTip(f"<big>{desc_heading} pour {treerow[0].text()}</big><br/><i>{help_text}</i>")

                    treerow.append(item)
                model.appendRow(treerow)
        finally:
            model.blockSignals(False)

    def _calculate_dashboard_kpis(self, result: list, colnames: list) -> dict:
        """Calcule les KPIs totaux du joueur en agrégeant les lignes de résultats."""
        hands_idx = colnames.index("n") if "n" in colnames else -1
        net_idx = colnames.index("net") if "net" in colnames else -1
        vpip_idx = colnames.index("vpip") if "vpip" in colnames else -1
        pfr_idx = colnames.index("pfr") if "pfr" in colnames else -1
        pf3_idx = colnames.index("pf3") if "pf3" in colnames else -1
        agg_idx = colnames.index("aggfac") if "aggfac" in colnames else -1
        currency_idx = colnames.index("currency") if "currency" in colnames else -1

        total_hands = 0
        net_by_currency: dict[str, float] = {}
        weighted_vpip = 0.0
        weighted_pfr = 0.0
        weighted_pf3 = 0.0
        weighted_agg = 0.0

        for row in result:
            h = int(row[hands_idx]) if hands_idx != -1 and row[hands_idx] is not None else 0
            if h <= 0:
                continue
            total_hands += h
            if net_idx != -1:
                add_by_currency(net_by_currency, row[currency_idx] if currency_idx != -1 else None, row[net_idx])

            # Agrégation pondérée par le nombre de mains
            weighted_vpip += (float(row[vpip_idx]) if vpip_idx != -1 and row[vpip_idx] is not None and row[vpip_idx] != -999 else 0.0) * h
            weighted_pfr += (float(row[pfr_idx]) if pfr_idx != -1 and row[pfr_idx] is not None and row[pfr_idx] != -999 else 0.0) * h
            weighted_pf3 += (float(row[pf3_idx]) if pf3_idx != -1 and row[pf3_idx] is not None and row[pf3_idx] != -999 else 0.0) * h
            weighted_agg += (float(row[agg_idx]) if agg_idx != -1 and row[agg_idx] is not None and row[agg_idx] != -999 else 0.0) * h

        # Dollars and euros are never added: a profile spanning rooms of both currencies
        # used to show their sum labelled EUR. ``net`` is the total only where there is a
        # single currency; ``net_by_currency`` always holds every one of them.
        currency = single_currency(net_by_currency)
        return {
            "hands": total_hands,
            "net": net_by_currency[currency] if currency is not None else None,
            "net_by_currency": net_by_currency,
            "vpip": (weighted_vpip / total_hands) if total_hands > 0 else 0.0,
            "pfr": (weighted_pfr / total_hands) if total_hands > 0 else 0.0,
            "pf3": (weighted_pf3 / total_hands) if total_hands > 0 else 0.0,
            "aggfac": (weighted_agg / total_hands) if total_hands > 0 else 0.0,
            "currency": currency or "",
        }

    def _get_refined_sql(self, query: str, holecards: bool, filter_widget, playerids, sitenos, limits, seats, groups, dates, games, currencies, num_hands, force_position: bool = False) -> str:
        """Adapte et affine la requête SQL brute en injectant les filtres actifs."""
        self._last_groups = groups

        tmp = self.sql.query[query]
        having = ""
        colshow = colshowsumm
        if "posn" in groups or force_position:
            colshow = colshowposn

        pname_column = next(x for x in self.columns if x[0] == "pname")
        if "allplayers" in groups:
            nametest = "(hp.playerId)"
            if holecards or "posn" in groups or force_position:
                pname = "'all players'"
                pname_column[colshow] = False
                if num_hands:
                    nametest = "(-1)"
            else:
                pname = "p.name"
                pname_column[colshow] = True
                if num_hands:
                    having = f" and count(1) > {num_hands:d} "
        else:
            nametest = str(tuple(playerids)).replace("L", "").replace(",)", ")") if playerids else "1 = 2"
            pname = "p.name"
            pname_column[colshow] = False

        tmp = tmp.replace("<player_test>", nametest)
        tmp = tmp.replace("<playerName>", pname)
        tmp = tmp.replace("<havingclause>", having)

        # Filtre sur les jeux
        gametest = ""
        if len(games) > 0:
            gametest = str(tuple(games)).replace("L", "").replace(",)", ")").replace("u'", "'")
            gametest = f"and gt.category in {gametest}"
        else:
            gametest = "and gt.category IS NULL"
        tmp = tmp.replace("<game_test>", gametest)

        # Filtre devises
        currencytest = str(tuple(currencies)).replace(",)", ")").replace("u'", "'")
        currencytest = f"AND gt.currency in {currencytest}"
        tmp = tmp.replace("<currency_test>", currencytest)

        # Filtre sites
        sitetest = ""
        if len(sitenos) > 0:
            sitetest = str(tuple(sitenos)).replace("L", "").replace(",)", ")").replace("u'", "'")
            sitetest = f"and gt.siteId in {sitetest}"
        else:
            sitetest = "and gt.siteId IS NULL"
        tmp = tmp.replace("<site_test>", sitetest)

        # Filtre sièges
        if seats:
            tmp = tmp.replace("<seats_test>", f"between {seats['from']} and {seats['to']}")
            if "seats" in groups:
                tmp = tmp.replace("<groupbyseats>", ",h.seats")
                tmp = tmp.replace("<orderbyseats>", ",h.seats")
            else:
                tmp = tmp.replace("<groupbyseats>", "")
                tmp = tmp.replace("<orderbyseats>", "")
        else:
            tmp = tmp.replace("<seats_test>", "between 0 and 100")
            tmp = tmp.replace("<groupbyseats>", "")
            tmp = tmp.replace("<orderbyseats>", "")

        bbtest = filter_widget.get_limits_where_clause(limits)
        tmp = tmp.replace("<gtbigBlind_test>", bbtest)

        if holecards:
            tmp = tmp.replace("<hgametypeId>", "hp.startcards")
            tmp = tmp.replace(
                "<orderbyhgametypeId>",
                ",case when floor((hp.startcards-1)/13) >= mod((hp.startcards-1),13) then hp.startcards + 0.1 "
                " else 13*mod((hp.startcards-1),13) + floor((hp.startcards-1)/13) + 1 "
                " end desc ",
            )
        else:
            tmp = tmp.replace("<orderbyhgametypeId>", "")
            groupLevels = "limits" not in groups
            if groupLevels:
                tmp = tmp.replace("<hgametypeId>", "p.name")
            else:
                tmp = tmp.replace("<hgametypeId>", "h.gametypeId")

        # dates
        tmp = tmp.replace("<datestest>", f" between '{dates[0]}' and '{dates[1]}'")
        tmp = tmp.replace("<flagtest>", self._detail_sql)
        tmp = tmp.replace("<cardstest>", "")  # part of the flag test

        # Position (groupement)
        plposition_column = next(x for x in self.columns if x[0] == "plposition")
        if "posn" in groups or force_position:
            tmp = tmp.replace("<position>", "hp.position")
            plposition_column[colshow] = True
        else:
            tmp = tmp.replace("<position>", "gt.base")
            plposition_column[colshow] = False

        if self.db.backend == 2:  # MySQL InnoDB
            tmp = tmp.replace("<signed>", "signed ")
        else:
            tmp = tmp.replace("<signed>", "")

        return tmp

    def _get_refined_sql_profit(self, playerids, sitenos, limits, dates, games, currencies, filter_widget) -> str:
        """Formate la requête chronologique de profit avec les filtres actifs."""
        tmp = self.sql.query["getRingProfitAllHandsPlayerIdSiteInDollars"]
        nametest = str(tuple(playerids)).replace("L", "").replace(",)", ")") if playerids else "1 = 2"
        sitetest = str(tuple(sitenos)).replace("L", "").replace(",)", ")") if sitenos else "1 = 2"

        gametest = ""
        if len(games) > 0:
            gametest = str(tuple(games)).replace("L", "").replace(",)", ")").replace("u'", "'")
            gametest = f"and gt.category in {gametest}"
        else:
            gametest = "and gt.category IS NULL"

        currencytest = str(tuple(currencies)).replace(",)", ")").replace("u'", "'")
        currencytest = f"AND gt.currency in {currencytest}"

        bbtest = filter_widget.get_limits_where_clause(limits)

        tmp = tmp.replace("<player_test>", nametest)
        tmp = tmp.replace("<site_test>", sitetest)
        tmp = tmp.replace("<startdate_test>", dates[0])
        tmp = tmp.replace("<enddate_test>", dates[1])
        tmp = tmp.replace("<limit_test>", bbtest)
        tmp = tmp.replace("<game_test>", gametest)
        # The profit graph viewer shares this template, which has no placeholder
        # for the dialog's clauses: they follow the currency test.
        tmp = tmp.replace("<currency_test>", currencytest + self._detail_sql)
        tmp = tmp.replace(",)", ")")
        return tmp
