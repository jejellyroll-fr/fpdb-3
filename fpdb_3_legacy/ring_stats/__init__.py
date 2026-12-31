"""__init__.py

Point d'entrée du package ring_stats.
Exporte la classe GuiRingPlayerStats modernisée, héritant de QSplitter pour
conserver une compatibilité descendante totale avec fpdb.pyw, mais hébergeant
l'architecture d'onglets asynchrones.
"""

from __future__ import annotations

import contextlib
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import Card, Database, Filters, gui_empty_state
from fpdb_3_legacy.analytics_query import Query
from fpdb_3_legacy.filter_model import ApplyRequest
from fpdb_3_legacy.holdem_ranges import NotHoldem, build_range, cell_hand_ids
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.report_layout import ReportLayout
from fpdb_3_legacy.ring_stats.base import ModernStatsWidget
from fpdb_3_legacy.ring_stats.controller import RingStatsController, position_source_sql
from fpdb_3_legacy.ring_stats.money import add_by_currency, single_currency
from fpdb_3_legacy.ring_stats.views.dashboard_view import DashboardTab
from fpdb_3_legacy.ring_stats.views.positional_view import PositionalTab, PositionHandsDialog
from fpdb_3_legacy.ring_stats.views.starting_hands_view import StartingHandsTab
from fpdb_3_legacy.ring_stats.views.table_view import StatsTableView
from fpdb_3_legacy.stake_keys import parse_stake_keys

log = get_logger("ring_stats_main")

colalias, colheading, colshowsumm, colshowposn, colformat, coltype, colxalign = (0, 1, 2, 3, 4, 5, 6)


def _sum_hand_rows(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """One entry per starting hand: the report has a row for each stake it was played at.

    The net is kept per currency (``net_by_currency``); ``net`` is the total only where the
    hand was played in a single currency, and ``None`` where dollars and euros would have
    had to be added together.
    """
    stats: dict[str, dict[str, Any]] = {}
    vpip_hands: dict[str, float] = {}
    for row in rows:
        hand = row["hand"]
        if not hand:
            continue
        cell = stats.setdefault(hand, {"n": 0.0, "net": None, "vpip": 0.0, "net_by_currency": {}})
        n = row["n"] or 0.0
        cell["n"] += n
        add_by_currency(cell["net_by_currency"], row.get("currency"), row["net"])
        currency = single_currency(cell["net_by_currency"])
        cell["net"] = cell["net_by_currency"][currency] if currency is not None else None
        vpip = row["vpip"]
        if vpip is not None and n:
            # Running average, weighted by the hands behind each row.
            vpip_hands[hand] = vpip_hands.get(hand, 0.0) + n
            cell["vpip"] += (vpip - cell["vpip"]) * n / vpip_hands[hand]
    return stats


class GuiRingPlayerStats(QSplitter):
    """Widget principal de statistiques Cash Game (Ring Player Stats) modernisé.

    Conserve le comportement d'origine (Splitter avec filtres à gauche)
    mais remplace les tableaux bruts de droite par un QTabWidget moderne
    contenant les tableaux de bord, graphes, heatmaps de positions et starting hands.
    """

    def __init__(self, config, querylist, mainwin, debug=True) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self.debug = debug
        self.conf = config
        self.main_window = mainwin
        self.sql = querylist

        # Initialisation de la base de données
        self.db = Database.Database(self.conf, sql=self.sql)
        self.cursor = self.db.cursor

        # Filtres détaillés d'origine
        self.handtests: list[list[Any]] = [
            ["gt.maxSeats", "Size of Table", 2, 10],
            ["h.playersVpi", "Players who VPI", 0, 10],
            ["h.playersAtStreet1", "Players at Flop", 0, 10],
            ["h.playersAtStreet2", "Players at Turn", 0, 10],
            ["h.playersAtStreet3", "Players at River", 0, 10],
            ["h.playersAtStreet4", "Players at Street7", 0, 10],
            ["h.playersAtShowdown", "Players at Showdown", 0, 10],
            ["h.street0Raises", "Bets to See Flop", 0, 5],
            ["h.street1Raises", "Bets to See Turn", 0, 5],
            ["h.street2Raises", "Bets to See River", 0, 5],
            ["h.street3Raises", "Bets to See Street7", 0, 5],
            ["h.street4Raises", "Bets to See Showdown", 0, 5],
        ]
        self.cardstests: list[list[Any]] = [
            [Card.DATABASE_FILTERS["pair"], "Pocket pairs"],
            [Card.DATABASE_FILTERS["suited"], "Suited"],
            [Card.DATABASE_FILTERS["suited_connectors"], "Suited connectors"],
            [Card.DATABASE_FILTERS["offsuit"], "Offsuit"],
            [Card.DATABASE_FILTERS["offsuit_connectors"], "Offsuit connectors"],
        ]
        self.detailFilters: list[tuple[str, int, int]] = []
        self.cardsFilters: list[str] = []
        self.columns = self.conf.get_gui_cash_stat_params()

        # 1. Barre latérale des filtres (Gauche)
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
            "SeatSep": True,
            "Dates": True,
            "Groups": True,
            "GroupsAll": True,
            "Button1": True,
            "Button2": True,
        }
        self.filters = Filters.Filters(self.db, display=filters_display)
        self.filters.native_detail_filters = lambda: (self.detailFilters, self.cardsFilters)
        self.filters.registerButton1Name("Filters")
        self.filters.registerButton1Callback(self.showDetailFilter)
        self.filters.registerButton2Name("Refresh Stats")
        self.filters.registerButton2Callback(self.refreshStats)

        self.columns_button = QPushButton(_("Columns"))
        self.columns_button.clicked.connect(self.showColumnConfig)
        if self.filters.layout() is None:
            raise RuntimeError("ring-stat filters were created without a layout")
        self.filters.add_extra_row(self.columns_button)  # above the folded options (#1088)

        self.addWidget(self.filters.build_sidebar())  # Apply stays in view (#951)

        # 2. Zone d'affichage des statistiques modernisée (Droite)
        self.stats_tabs = ModernStatsWidget(self)
        # Measure the actual tab widget against the explicit report spacing.
        # Native styles may otherwise inset the layout item by a few pixels.
        self.stats_tabs.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)

        # Onglet 1 : Tableau de Bord
        self.dashboard_tab = DashboardTab(self.stats_tabs)
        self.stats_tabs.addTab(self.dashboard_tab, _("Dashboard"))

        # Onglet 2 : Tableaux détaillés
        self.table_tab = StatsTableView(self.stats_tabs, config=self.conf)
        self.stats_tabs.addTab(self.table_tab, _("Stats Tables"))

        # Onglet 3 : Heatmap des Positions
        self.position_tab = PositionalTab(self.stats_tabs)
        self._position_dialogs: list[QDialog] = []
        self._position_replayers: list[QWidget] = []
        self._position_database_close_pending = False
        self._position_database_closed = False
        self.position_tab.hands_requested.connect(self._open_position_hands)
        self.stats_tabs.addTab(self.position_tab, _("Positions"))

        # Onglet 4 : Starting Hands
        self.hands_tab = StartingHandsTab(self.stats_tabs)
        self.hands_tab.cell_activated.connect(self._on_range_cell_activated)
        self.stats_tabs.addTab(self.hands_tab, _("Starting Hands"))

        # The applied filters, as chips above the results (#951).
        self.active_filters = self.filters.create_active_bar(apply_button=2)
        results = QWidget()
        results_layout = QVBoxLayout(results)
        results_layout.setContentsMargins(0, 0, 0, 0)
        results_layout.setSpacing(4)
        self.report_layout = ReportLayout(results, self.active_filters)
        self.report_layout.set_results(self.stats_tabs)
        self.addWidget(results)

        # Configuration des étirements
        self.setStretchFactor(0, 0)
        self.setStretchFactor(1, 1)

        # 3. Contrôleur
        self.controller = RingStatsController(self.db, self.conf, self.sql)
        self._pending_request: ApplyRequest | None = None  # the load whose parts are arriving (#1087)
        self.controller.dashboard_data_ready.connect(self._on_dashboard_ready)
        self.controller.summary_model_ready.connect(self.table_tab.set_summary_model)
        self.controller.hand_model_ready.connect(self.table_tab.set_hand_model)
        self.controller.hand_model_ready.connect(self.update_hands_tab_data)
        self.controller.position_data_ready.connect(self.position_tab.update_position_data)
        self.controller.no_data_found.connect(self.handle_no_data_found)
        self.controller.hands_skipped.connect(self.clear_hand_results)

    def shutdown_workers(self) -> None:
        """Stop DB workers from both the controller and the tab widget.

        Called by fpdb.pyw ``close_tab`` before ``deleteLater``: a widget
        removed from a QTabWidget does not receive ``closeEvent``, so without
        this the QThreads would outlive the tab.
        """
        pending, self._pending_request = self._pending_request, None
        if pending is not None:
            self.filters.mark_cancelled(pending)  # answers still in flight must not be shown
        self._close_position_dialogs()
        self.controller.shutdown_workers()
        self.stats_tabs.shutdown_workers()

    def _close_position_dialogs(self) -> None:
        for dialog in tuple(self._position_dialogs):
            dialog.close()

    def _open_position_hands(self, role: str, metric: str, currency: str) -> None:
        """Keep the applied query and generation local to this independent window."""
        row = self.position_tab.position_stats.get(role)
        source = getattr(self.controller, "_position_sql", "")
        if not row or not source:
            return
        generation, db = self.controller._generation, self.db
        snapshot = dict(row)

        def current():
            return self.db is db and self.controller._generation == generation

        def query(subset, limit, offset, descending):
            return position_source_sql(source, snapshot, subset, mysql=db.backend == 2,
                                       limit=limit, offset=offset, descending=descending,
                                       currency=currency if metric == "net" else None)

        def replay(hand_id):
            if not current():
                raise ValueError(_("The applied selection has changed. Select the position again."))
            from fpdb_3_legacy import GuiReplayer

            player = GuiReplayer.GuiReplayer(self.conf, self.sql, self.main_window, [int(hand_id)], db=db)
            player.play_hand(0)
            player.raise_()
            player.activateWindow()
            player.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self._position_replayers.append(player)
            player.destroyed.connect(lambda _obj=None, p=player: self._position_replayer_closed(p))

        dialog = PositionHandsDialog(db, query, current, replay, role, metric, self)
        self._position_dialogs.append(dialog)
        dialog.finished.connect(lambda _result, d=dialog: self._position_dialogs.remove(d)
                                if d in self._position_dialogs else None)
        dialog.show()

    def _on_dashboard_ready(self, stats: dict[str, Any], profit: list[Any]) -> None:
        """Show the dashboard part of a load, which is what the report's chips describe (#1087)."""
        self.dashboard_tab.update_data(stats, profit)
        pending, self._pending_request = self._pending_request, None
        if pending is not None:
            self.filters.mark_displayed(pending)

    def _position_replayer_closed(self, player) -> None:
        if player in self._position_replayers:
            self._position_replayers.remove(player)
        if self._position_database_close_pending and not self._position_replayers:
            self.close_owned_database()

    def close_owned_database(self) -> None:
        """Keep the connection alive if a replay refuses to close."""
        if self._position_database_closed:
            return
        self._position_database_close_pending = True
        for player in tuple(self._position_replayers):
            if player.close():
                self._position_replayer_closed(player)
        if not self._position_replayers and not self._position_database_closed:
            with contextlib.suppress(Exception):
                self.db.disconnect()
            self._position_database_closed = True
            self._position_database_close_pending = False

    def handle_no_data_found(self, reason: str = "") -> None:
        """Explique pourquoi l'onglet est vide (filtre incomplet, base vide, ...)."""
        # Before the popup: what is behind it must not be the previous selection's.
        self.clear_results()
        pending, self._pending_request = self._pending_request, None
        if pending is not None:
            # No result came back: the chips must not describe the empty screen (#1087).
            self.filters.mark_failed(pending)
            self.filters.clear_applied()
        try:
            no_data_reason = gui_empty_state.NoDataReason(reason)
        except ValueError:
            no_data_reason = gui_empty_state.NoDataReason.NO_ROWS
        gui_empty_state.show_no_data(self, no_data_reason, context="Ring player stats", db=self.db)
        self.db.rollback()

    def clear_results(self) -> None:
        """Empty every view."""
        self.dashboard_tab.update_data({}, [])
        self.table_tab.clear()
        self.position_tab.update_position_data({})
        self.hands_tab.clear()

    def clear_hand_results(self) -> None:
        """Empty the views fed by the hand report."""
        self.table_tab.clear_hand_table()
        self.hands_tab.clear()

    def refreshStats(self, checkState=None) -> None:
        """Déclenché lors d'un rafraîchissement des filtres."""
        self._pending_request = self.filters.mark_applied()
        self._close_position_dialogs()
        self.position_tab.clear_positions()
        # Forcer la mise à jour des feuilles de style pour s'adapter à un changement de thème
        self._apply_theme()

        # Lancer le rechargement des requêtes
        self.controller.refresh_all(
            self.filters,
            detail_filters=self.detailFilters,
            cards_filters=self.cardsFilters,
        )

    def refresh_theme(self, colors=None, theme_colors=None) -> None:
        """Appelé par ThemeManager.apply_legacy_polish() lors d'un changement de thème.

        Ré-applique la feuille de style QSS sur le conteneur d'onglets et
        propage la mise à jour des couleurs à tous les onglets enfants.
        """
        self._apply_theme()

    def _apply_theme(self) -> None:
        """Ré-applique les styles du thème à tous les composants."""
        self.stats_tabs.apply_theme_stylesheet()
        self.dashboard_tab.refresh_theme()
        self.position_tab.refresh_theme()
        self.hands_tab.refresh_theme()
        self.table_tab.refresh_theme()

    def update_hands_tab_data(self, model: QStandardItemModel) -> None:
        """Intercepte le modèle de mains détaillé pour mettre à jour la grille/graphe de starting hands."""
        # Every row of the report: the table model only holds the first ones.
        rows = model.property("hand_rows") or []

        categories = model.property("categories") or []
        log.info("Active categories for hands tab: %s", categories)

        # Déterminer la variante Omaha
        variant = "omaha4"
        if any(cat in categories for cat in ["5_omahahi", "5_omahalo"]):
            variant = "omaha5"
        elif any(cat in categories for cat in ["6_omahahi", "6_omahalo"]):
            variant = "omaha6"

        is_holdem = True
        if categories:
            if not any("holdem" in cat for cat in categories):
                is_holdem = False
        else:
            # Vérifier le type de jeu sur la première ligne en guise de fallback
            if rows:
                first_game_name = rows[0]["hand"]
                # Omaha contient généralement des suffixes comme ss, ds, ou des nombres à 4 chiffres
                if any(suffix in first_game_name.lower() for suffix in ["ss", "ds", "rainbow"]):
                    is_holdem = False
                else:
                    parts = first_game_name.split()
                    if parts and len(parts[0]) > 3:
                        is_holdem = False

        if is_holdem:
            hand_stats = _sum_hand_rows(rows)
            self.hands_tab.update_holdem_data(hand_stats)
            self._refresh_filtered_range()
        else:
            omaha_rows = [{"hand": row["hand"], "n": row["n"] or 0} for row in rows if row["hand"]]
            self.hands_tab.update_omaha_data(omaha_rows, variant)

    def _analytics_range_filters(self) -> dict[str, Any]:
        """Translate the visible ring-stats filters to the analytics engine."""
        filters: dict[str, Any] = {}
        selected = (
            ("site", self.filters.getSites()),
            ("game", self.filters.getGames()),
            ("currency", self.filters.getCurrencies()),
        )
        for name, values in selected:
            if values:
                filters[name] = values
        # Always sent: no stake checked selects no hands, as in the statistics
        # tables, and the checkbox keys are not limit types (#971).
        filters["stakes"] = parse_stake_keys(self.filters.getLimits())
        # This is the cash report: tournament hands at the same stake stay out.
        filters["tournament"] = False
        seats = self.filters.getSeats()
        if seats:
            filters["seats"] = {"min": seats.get("from"), "max": seats.get("to")}
        dates = self.filters.getDates()
        if dates:
            filters["date_from"], filters["date_to"] = dates
        # The players the ring statistics read -- a room's whole alias group or a hero
        # profile (#434) -- each on its own site: the same name on another room is
        # someone else.
        identities = self.filters.get_selected_identities()
        if identities:
            filters["identity"] = identities
        cards = self.filters.getCards()
        selected_cards = [hand for hand, enabled in cards.items() if enabled]
        if selected_cards:
            filters["starting_hand"] = selected_cards
        return filters

    def _refresh_filtered_range(self) -> None:
        """Build and display the analytics range for the active ring filters.

        The legacy hand table remains the fallback if a database lacks the
        analytics tables, a partially upgraded installation rejects one of the
        translated filters, the population is not all Hold'em, it has no
        analytics rows or the "Filters" dialog narrows it, which the analytics
        engine cannot express.  That keeps the production tab usable while making the
        range entry point part of the normal Hold'em refresh path.
        """
        if self.detailFilters or self.cardsFilters:
            self.hands_tab.show_range_note(
                _("Showing the hand report: the filtered range does not apply the detailed filters."),
            )
            return
        try:
            query = Query(metric="opportunities", filters=self._analytics_range_filters())
            matrix = build_range(self.db, query, require_holdem=True)
        except NotHoldem as exc:
            log.info("Keeping the hand report grid: %s", exc)
            self.hands_tab.show_range_note(
                _("Showing the hand report: the filtered range needs a selection of Hold'em games only."),
            )
            return
        except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            log.warning("Unable to refresh the filtered Hold'em range", exc_info=True)
            return
        if not matrix.total_opportunities and self.hands_tab.holdem_hand_stats:
            log.info("Keeping the hand report grid: no analytics rows match the filters")
            self.hands_tab.show_range_note(
                _("Showing the hand report: no analyzed actions match these hands."),
            )
            return
        self.hands_tab.update_range_data(matrix)

    def _on_range_cell_activated(self, hand_text: str) -> None:
        """Resolve a clicked range cell to its exact hand ids for the host."""
        matrix = self.hands_tab.range_matrix
        if matrix is None:
            return
        try:
            hand_ids = cell_hand_ids(self.db, matrix.query, hand_text)
        except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            log.warning("Unable to drill down into range cell %s", hand_text, exc_info=True)
            return
        # Hosts that expose a hand-list hook can open it; keeping the ids on the
        # tab also gives lightweight integrations a deterministic drill-down.
        self.hands_tab.range_hand_ids = hand_ids
        opener = getattr(self.main_window, "open_hand_ids", None)
        if callable(opener):
            opener(hand_ids)

    def showColumnConfig(self) -> None:
        """Affiche la boîte de dialogue de configuration des colonnes."""
        dialog = QDialog(self.main_window)
        dialog.setWindowTitle(_("Column Configuration"))
        layout = QVBoxLayout(dialog)

        table = QTableWidget()
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Column", "Summary", "Position"])
        table.verticalHeader().setVisible(False)
        table.setRowCount(len(self.columns))

        for row, col in enumerate(self.columns):
            item_name = QTableWidgetItem(col[colheading])
            item_name.setFlags(item_name.flags() ^ Qt.ItemFlag.ItemIsEditable)
            table.setItem(row, 0, item_name)

            item_summ = QTableWidgetItem()
            item_summ.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            item_summ.setCheckState(Qt.CheckState.Checked if col[colshowsumm] else Qt.CheckState.Unchecked)
            table.setItem(row, 1, item_summ)

            item_posn = QTableWidgetItem()
            item_posn.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            item_posn.setCheckState(Qt.CheckState.Checked if col[colshowposn] else Qt.CheckState.Unchecked)
            table.setItem(row, 2, item_posn)

        table.resizeColumnsToContents()
        layout.addWidget(table)

        button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        button_box.accepted.connect(dialog.accept)
        button_box.rejected.connect(dialog.reject)
        layout.addWidget(button_box)

        if dialog.exec() == QDialog.DialogCode.Accepted:
            for row in range(len(self.columns)):
                summary_item = table.item(row, 1)
                position_item = table.item(row, 2)
                if summary_item is None or position_item is None:
                    raise RuntimeError(f"column configuration row {row} is incomplete")
                self.columns[row][colshowsumm] = summary_item.checkState() == Qt.CheckState.Checked
                self.columns[row][colshowposn] = position_item.checkState() == Qt.CheckState.Checked

            self.conf.save_gui_cash_stats()
            self.conf.save()
            self.refreshStats(None)

    def showDetailFilter(self, checkState) -> None:
        """Affiche les filtres avancés (Pocket Pairs, Suited Connectors, etc.)."""
        detailDialog = QDialog(self.main_window)
        detailDialog.setWindowTitle(_("Detailed Filters"))

        handbox = QVBoxLayout()
        detailDialog.setLayout(handbox)

        label = QLabel(_("Hand Filters:"))
        handbox.addWidget(label)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        grid = QGridLayout()
        handbox.addLayout(grid)
        for row, htest in enumerate(self.handtests):
            cb = QCheckBox()
            lbl_from = QLabel(htest[1])
            lbl_tween = QLabel(_("between"))
            lbl_to = QLabel(_("and"))
            sb1 = QSpinBox()
            sb1.setRange(0, 10)
            sb1.setValue(htest[2])
            sb2 = QSpinBox()
            sb2.setRange(0, 10)
            sb2.setValue(htest[3])

            for df in self.detailFilters:
                if df[0] == htest[0]:
                    cb.setChecked(True)
                    break

            grid.addWidget(cb, row, 0)
            grid.addWidget(lbl_from, row, 1, Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(lbl_tween, row, 2)
            grid.addWidget(sb1, row, 3)
            grid.addWidget(lbl_to, row, 4)
            grid.addWidget(sb2, row, 5)

            htest[4:7] = [cb, sb1, sb2]

        label = QLabel(_("Restrict to hand types:"))
        handbox.addWidget(label)
        for ctest in self.cardstests:
            hbox = QHBoxLayout()
            handbox.addLayout(hbox)
            cb = QCheckBox()
            if ctest[0] in self.cardsFilters:
                cb.setChecked(True)
            label = QLabel(ctest[1])
            hbox.addWidget(cb)
            hbox.addWidget(label)
            ctest[2:3] = [cb]

        btnBox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        handbox.addWidget(btnBox)
        btnBox.accepted.connect(detailDialog.accept)
        btnBox.rejected.connect(detailDialog.reject)

        if detailDialog.exec():
            self.detailFilters = []
            for ht in self.handtests:
                if ht[4].isChecked():
                    self.detailFilters.append((ht[0], ht[5].value(), ht[6].value()))
                ht[2], ht[3] = ht[5].value(), ht[6].value()
            self.cardsFilters = []
            for ct in self.cardstests:
                if ct[2].isChecked():
                    self.cardsFilters.append(ct[0])
            self.refreshStats(None)
