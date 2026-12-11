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
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from fpdb_3_legacy import Card, Database, Filters, gui_empty_state
from fpdb_3_legacy.analytics_query import Query
from fpdb_3_legacy.holdem_ranges import NotHoldem, build_range, cell_hand_ids
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.ring_stats.base import ModernStatsWidget
from fpdb_3_legacy.ring_stats.controller import RingStatsController
from fpdb_3_legacy.ring_stats.views.dashboard_view import DashboardTab
from fpdb_3_legacy.ring_stats.views.positional_view import PositionalTab
from fpdb_3_legacy.ring_stats.views.starting_hands_view import StartingHandsTab
from fpdb_3_legacy.ring_stats.views.table_view import StatsTableView
from fpdb_3_legacy.stake_keys import parse_stake_keys

log = get_logger("ring_stats_main")

colalias, colheading, colshowsumm, colshowposn, colformat, coltype, colxalign = (0, 1, 2, 3, 4, 5, 6)


def _sum_hand_rows(model: QStandardItemModel, hand_col: int) -> dict[str, dict[str, float]]:
    """One entry per starting hand: the report has a row for each stake it was played at."""
    columns = {}
    for col in range(model.columnCount()):
        header = model.horizontalHeaderItem(col)
        if header:
            columns[header.data(Qt.ItemDataRole.UserRole + 10)] = col

    def number(row: int, alias: str) -> float | None:
        item = model.item(row, columns[alias]) if alias in columns else None
        try:
            return float(item.text().replace("%", "").replace("€", "").replace(" ", "")) if item else None
        except ValueError:
            return None

    stats: dict[str, dict[str, float]] = {}
    vpip_hands: dict[str, float] = {}
    for row in range(model.rowCount()):
        item_hand = model.item(row, hand_col)
        hand = item_hand.text() if item_hand else ""
        if not hand:
            continue
        cell = stats.setdefault(hand, {"n": 0.0, "net": 0.0, "vpip": 0.0})
        n = number(row, "n") or 0.0
        cell["n"] += n
        cell["net"] += number(row, "net") or 0.0
        vpip = number(row, "vpip")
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
        self.filters.registerButton1Name("Filters")
        self.filters.registerButton1Callback(self.showDetailFilter)
        self.filters.registerButton2Name("Refresh Stats")
        self.filters.registerButton2Callback(self.refreshStats)

        self.columns_button = QPushButton(_("Columns"))
        self.columns_button.clicked.connect(self.showColumnConfig)
        filters_layout = self.filters.layout()
        if filters_layout is None:
            raise RuntimeError("ring-stat filters were created without a layout")
        filters_layout.addWidget(self.columns_button)

        sidebar_scroll = QScrollArea()
        sidebar_scroll.setObjectName("filterSidebar")
        sidebar_scroll.setWidget(self.filters)
        self.addWidget(sidebar_scroll)

        # 2. Zone d'affichage des statistiques modernisée (Droite)
        self.stats_tabs = ModernStatsWidget(self)

        # Onglet 1 : Tableau de Bord
        self.dashboard_tab = DashboardTab(self.stats_tabs)
        self.stats_tabs.addTab(self.dashboard_tab, _("Dashboard"))

        # Onglet 2 : Tableaux détaillés
        self.table_tab = StatsTableView(self.stats_tabs, config=self.conf)
        self.stats_tabs.addTab(self.table_tab, _("Stats Tables"))

        # Onglet 3 : Heatmap des Positions
        self.position_tab = PositionalTab(self.stats_tabs)
        self.stats_tabs.addTab(self.position_tab, _("Position Heatmap"))

        # Onglet 4 : Starting Hands
        self.hands_tab = StartingHandsTab(self.stats_tabs)
        self.hands_tab.cell_activated.connect(self._on_range_cell_activated)
        self.stats_tabs.addTab(self.hands_tab, _("Starting Hands"))

        self.addWidget(self.stats_tabs)

        # Configuration des étirements
        self.setStretchFactor(0, 0)
        self.setStretchFactor(1, 1)

        # 3. Contrôleur
        self.controller = RingStatsController(self.db, self.conf, self.sql)
        self.controller.dashboard_data_ready.connect(self.dashboard_tab.update_data)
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
        self.controller.shutdown_workers()
        self.stats_tabs.shutdown_workers()

    def close_owned_database(self) -> None:
        """Release the connection created for this tab."""
        with contextlib.suppress(Exception):
            self.db.disconnect()

    def handle_no_data_found(self, reason: str = "") -> None:
        """Explique pourquoi l'onglet est vide (filtre incomplet, base vide, ...)."""
        # Before the popup: what is behind it must not be the previous selection's.
        self.clear_results()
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
        # Forcer la mise à jour des feuilles de style pour s'adapter à un changement de thème
        self._apply_theme()

        # Lancer le rechargement des requêtes
        self.controller.refresh_all(self.filters)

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
        omaha_rows = []

        # Trouver la colonne qui contient les cartes de départ (Hand)
        hand_col_idx = 0
        try:
            hand_heading = next(x for x in self.columns if x[0] == "hand")[1]
            for col in range(model.columnCount()):
                header_item = model.horizontalHeaderItem(col)
                if header_item and header_item.text() == hand_heading:
                    hand_col_idx = col
                    break
        except (AttributeError, IndexError, StopIteration, TypeError, ValueError):
            log.debug("Unable to resolve starting-hand column", exc_info=True)
            hand_col_idx = 0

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
            if model.rowCount() > 0:
                first_item = model.item(0, hand_col_idx)
                first_game_name = first_item.text() if first_item else ""
                # Omaha contient généralement des suffixes comme ss, ds, ou des nombres à 4 chiffres
                if any(suffix in first_game_name.lower() for suffix in ["ss", "ds", "rainbow"]):
                    is_holdem = False
                else:
                    parts = first_game_name.split()
                    if parts and len(parts[0]) > 3:
                        is_holdem = False

        if is_holdem:
            hand_stats = _sum_hand_rows(model, hand_col_idx)
            self.hands_tab.update_holdem_data(hand_stats)
            self._refresh_filtered_range()
        else:
            for row in range(model.rowCount()):
                item_hand = model.item(row, hand_col_idx)
                hand_text = item_hand.text() if item_hand else ""
                if not hand_text:
                    continue
                try:
                    n = float(model.item(row, 1).text()) if model.item(row, 1) else 0
                except (ValueError, TypeError):
                    n = 0
                omaha_rows.append({"hand": hand_text, "n": n})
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
        translated filters, the population is not all Hold'em or it has no
        analytics rows.  That keeps the production tab usable while making the
        range entry point part of the normal Hold'em refresh path.
        """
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
            sb2.setRange(2, 10)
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
