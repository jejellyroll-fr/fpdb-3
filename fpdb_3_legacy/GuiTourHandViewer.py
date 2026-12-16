#!/usr/bin/env python
from __future__ import annotations

# Copyright 2010-2011 Maxime Grandchamp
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
#
# This code once was in GuiReplayer.py and was split up in this and the former by zarturo.
# import L10n
# _ = L10n.get_translation()
import contextlib
from functools import partial
from io import StringIO
from typing import Any

from PySide6.QtCore import QCoreApplication, QSortFilterProxyModel, Qt
from PySide6.QtGui import QPainter, QPixmap, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QSplitter,
    QTableView,
    QVBoxLayout,
)

from fpdb_3_legacy import SQL, Card, Configuration, Database, Deck, Filters, GuiReplayer, Hand, gui_empty_state
from fpdb_3_legacy.hand_review_dialog import add_review_action
from fpdb_3_legacy.hand_share_dialog import add_share_actions
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_number
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_chip_graph import ChipGraphWindow
from fpdb_3_legacy.replay_chip_series import ChipSeries, build_chip_series
from fpdb_3_legacy.report_layout import ReportLayout
from fpdb_3_legacy.table_columns import ColumnLayout
from fpdb_3_legacy.table_export import EXPORT_ROLE, add_export_actions, install_copy_shortcut, raw_number

log = get_logger("gui_tour_hand_viewer")


def hands_in_tourney_selection(rows, *, categories, limits, buyins) -> list:
    """The hand ids whose tournament matches the Category, Limit and Buy-In filters (#650).

    ``rows`` are ``(hand id, category, limitType, buyin, fee, currency)`` from
    ``tourneyHandsInRangeSessionFilter``. Each filter holds the keys its check
    boxes were built from: the column value (``None`` for a NULL one), and for
    buy-ins ``Filters.tourney_buyin_key`` or ``"None"``. An empty filter
    restricts nothing, as in the other tournament views.
    """
    wanted_categories = set(categories)
    wanted_limits = set(limits)
    wanted_buyins = set(buyins)
    hand_ids = []
    for hand_id, category, limit_type, buyin, fee, currency in rows:
        buyin_key = "None" if buyin is None and fee is None else Filters.tourney_buyin_key(buyin, fee, currency)
        if wanted_categories and category not in wanted_categories:
            continue
        if wanted_limits and limit_type not in wanted_limits:
            continue
        if wanted_buyins and buyin_key not in wanted_buyins:
            continue
        hand_ids.append(hand_id)
    return hand_ids


class TourHandViewer(QSplitter):
    def __init__(self, config, querylist, mainwin) -> None:
        QSplitter.__init__(self, mainwin)
        self.config = config
        self.main_window = mainwin
        self.sql = querylist
        self.replayer: Any = None
        self.chip_graph_window: ChipGraphWindow | None = None
        self._chip_tourney: tuple[Any, Any] | None = None  # (site, tournament) of the curves on screen

        self.db = Database.Database(self.config, sql=self.sql)

        filters_display = {
            "Presets": True,
            "Heroes": True,
            "Sites": True,
            "Games": False,  # cash game
            "Tourney": True,
            "TourneyCat": True,
            "TourneyLim": True,
            "TourneyBuyin": True,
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
            "Button2": False,
        }

        self.filters = Filters.Filters(self.db, display=filters_display)
        self.filters.registerButton1Name(_("Load Hands"))
        self.filters.registerButton1Callback(self.loadHands)
        self.filters.registerCardsCallback(self.filter_cards_cb)

        scroll = self.filters.build_sidebar()  # Apply stays in view (#951)

        self.handsFrame = QFrame()
        self.handsFrame.setObjectName("handsSurface")
        self.handsVBox = QVBoxLayout()
        self.handsFrame.setLayout(self.handsVBox)
        self.active_filters = self.filters.create_active_bar(apply_button=1)
        self.report_layout = ReportLayout(self.handsFrame, self.active_filters)

        self.addWidget(scroll)
        self.addWidget(self.handsFrame)
        self.setStretchFactor(0, 0)
        self.setStretchFactor(1, 1)

        self.deck_instance = Deck.Deck(self.config, height=42, width=30)
        self.cardImages = self.init_card_images()

        # !Dict of colnames and their column idx in the model/ListStore
        self.colnum = {
            "Stakes": 0,
            "Players": 1,
            "Pos": 2,
            "Street0": 3,
            "Action0": 4,
            "Street1-4": 5,
            "Action1-4": 6,
            "Won": 7,
            "Bet": 8,
            "Net": 9,
            "Game": 10,
            "HandId": 11,
            "Total Pot": 12,
            "Rake": 13,
            "SiteHandNo": 14,
        }
        self.view = QTableView()
        self.view.setSelectionBehavior(QTableView.SelectRows)
        self.report_layout.set_results(self.view)  # the stretch goes to the hands, not the bar (#1084)
        self.model = QStandardItemModel(0, len(self.colnum), self.view)
        self.filterModel = QSortFilterProxyModel()
        self.filterModel.setSourceModel(self.model)
        self.filterModel.setSortRole(Qt.ItemDataRole.UserRole)

        self.view.setModel(self.filterModel)
        self.view.verticalHeader().hide()
        self.model.setHorizontalHeaderLabels(
            [
                "Stakes",
                "Nb Players",
                "Position",
                "Hands",
                "Preflop Action",
                "Board",
                "Postflop Action",
                "Won",
                "Bet",
                "Net",
                "Game",
                "HandId",
                "Total Pot",
                "Rake",
                "SiteHandId",
            ],
        )

        self.view.doubleClicked.connect(self.row_activated)
        setattr(self.view, "contextMenuEvent", self.contextMenu)

        def resize_rows(_index, start, end) -> None:
            for row in range(start, end + 1):
                self.view.resizeRowToContents(row)

        self.filterModel.rowsInserted.connect(
            resize_rows,
        )
        setattr(self.filterModel, "filterAcceptsRow", lambda row, sourceParent: self.is_row_in_card_filter(row))

        # Dragged and resized columns survive a reload and a restart; Ctrl+C copies (#944).
        self.column_keys = list(self.colnum)
        self._columns = ColumnLayout(
            self.view,
            "tourney_hand_viewer",
            self.config,
            key_for=lambda logical: self.column_keys[logical] if logical < len(self.column_keys) else None,
        )
        self._columns.install_header_menu()
        self._columns.restore()
        self._columns.fit()
        install_copy_shortcut(self.view)
        self.view.setSortingEnabled(True)

    def close_owned_database(self) -> None:
        """Release the connection created for this tab."""
        with contextlib.suppress(Exception):
            if self.chip_graph_window is not None:
                self.chip_graph_window.close()
        with contextlib.suppress(Exception):
            if self.replayer is not None:
                self.replayer.close()
                self.replayer = None
        with contextlib.suppress(Exception):
            self.db.disconnect()

    def init_card_images(self):
        suits = ("s", "h", "d", "c")
        ranks = (14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2)

        card_images = [0] * 53
        for j in range(13):
            for i in range(4):
                loc = Card.cardFromValueSuit(ranks[j], suits[i])
                card_image = self.deck_instance.card(suits[i], ranks[j])
                card_images[loc] = card_image
        back_image = self.deck_instance.back()
        card_images[0] = back_image
        return card_images

    def loadHands(self, checkState) -> None:
        request = self.filters.mark_applied()
        hand_ids = self.get_hand_ids_from_date_range(
            self.filters.getDates()[0],
            self.filters.getDates()[1],
        )
        # ! print(hand_ids)
        if self.reload_hands(hand_ids):
            # Only a load that went through describes what is shown: an aborted one
            # leaves a partly read table, which is nobody's population (#1087).
            self.filters.mark_displayed(request)
        else:
            self.filters.mark_cancelled(request)

    def get_hand_ids_from_date_range(self, start, end):
        q = self.db.sql.query["tourneyHandsInRangeSessionFilter"]
        q = q.replace("<datetest>", "between '" + start + "' and '" + end + "'")

        # Apply filters
        q = self.filters.replace_placeholders_with_filter_values(q)

        c = self.db.get_cursor()
        c.execute(q)
        return hands_in_tourney_selection(
            c.fetchall(),
            categories=self.filters.getTourneyCat(),
            limits=self.filters.getTourneyLim(),
            buyins=self.filters.getTourneyBuyin(),
        )

    def rankedhand(self, hand, game):
        ranks = {
            "0": 0,
            "2": 2,
            "3": 3,
            "4": 4,
            "5": 5,
            "6": 6,
            "7": 7,
            "8": 8,
            "9": 9,
            "T": 10,
            "J": 11,
            "Q": 12,
            "K": 13,
            "A": 14,
        }
        suits = {"x": 0, "s": 1, "c": 2, "d": 3, "h": 4}

        if game == "holdem":
            card1 = ranks[hand[0]]
            card2 = ranks[hand[3]]
            suit1 = suits[hand[1]]
            suit2 = suits[hand[4]]
            if card1 < card2:
                (card1, card2) = (card2, card1)
                (suit1, suit2) = (suit2, suit1)
            if suit1 == suit2:
                suit1 += 4
            return card1 * 14 * 14 + card2 * 14 + suit1
        return 0

    def reload_hands(self, handids) -> bool:
        """Show ``handids``; False when the user aborted, leaving them partially read (#1087)."""
        self.hands = {}
        self._close_chip_graph()  # it plots hands that are no longer loaded
        self.model.removeRows(0, self.model.rowCount())
        if len(handids) == 0:
            gui_empty_state.show_no_data(
                self,
                context="Tournament hand viewer",
                db=self.db,
                tables=("Hands", "Tourneys"),
            )
            return True  # an empty population is an answer about these filters
        aborted = False
        progress = QProgressDialog("Loading hands", "Abort", 0, len(handids), self)
        progress.setValue(0)
        progress.show()
        try:
            for idx, handid in enumerate(handids):
                if progress.wasCanceled():
                    aborted = True
                    break
                self.hands[handid] = self.importhand(handid)
                self.addHandRow(handid, self.hands[handid])

                progress.setValue(idx + 1)
                if idx % 10 == 0:
                    QCoreApplication.processEvents()
                    self._fit_columns()
        finally:
            progress.close()
        self._fit_columns()
        return not aborted

    def _fit_columns(self) -> None:
        """Fit the columns to the hands, keeping the widths the user set (#944)."""
        columns = getattr(self, "_columns", None)
        if columns is not None:
            columns.fit()
        else:
            self.view.resizeColumnsToContents()

    def addHandRow(self, handid, hand) -> None:
        hero = hand.hero or self.filters.get_hero_for_site(hand.sitename, hand)
        if not hero:
            log.warning(f"Hero not found for site: {hand.sitename}")
            return

        log.debug(f"Processing hand: {handid} for hero: {hero}")
        log.debug(f"completed info from hand: {hand!s}")

        won = 0
        if hero in list(hand.collectees.keys()):
            won = hand.collectees[hero]
        log.debug(f"Hero winnings (won): {won}")

        bet = 0
        if hero in list(hand.pot.committed.keys()):
            bet = hand.pot.committed[hero]
        log.debug(f"Hero committed (bet): {bet}")

        # Same accounting as Hand.calculate_net_collected and the cash viewer:
        # Pot.removeMoney already took uncalled bets out of committed (#653).
        net = won - bet
        log.debug(f"Net calculated (won - bet): {net}")

        pos = hand.get_player_position(hero)
        log.debug(f"Hero position: {pos}")

        nbplayers = len(hand.players)
        log.debug(f"Number of players in hand: {nbplayers}")

        totalpot = hand.totalpot
        log.debug(f"Total pot: {totalpot}")

        # Hand.totalPot sets no per-hand rake for tournaments; what it holds is the rake.
        rake = getattr(hand, "rake", None) or 0
        log.debug(f"Rake: {rake}")

        sitehandid = hand.handid
        log.debug(f"Site hand ID: {sitehandid}")

        gt = hand.gametype["category"]
        log.debug(f"Game type: {gt}")

        row = []
        if hand.gametype["base"] == "hold":
            board = []
            board.extend(hand.board.get("FLOP", []))
            board.extend(hand.board.get("TURN", []))
            board.extend(hand.board.get("RIVER", []))
            log.debug(f"Board cards: {board}")

            pre_actions = hand.get_actions_short(hero, "PREFLOP")
            log.debug(f"Preflop actions for hero: {pre_actions}")

            post_actions = ""
            if "F" not in pre_actions:  # if player hasn't folded preflop
                post_actions = hand.get_actions_short_streets(
                    hero,
                    "FLOP",
                    "TURN",
                    "RIVER",
                )
            log.debug(f"Postflop actions for hero: {post_actions}")

            row = [
                hand.getStakesAsString(),
                str(nbplayers),
                pos,
                hand.join_holecards(hero),
                pre_actions,
                " ".join(board),
                post_actions,
                format_number(won),
                format_number(bet),
                format_number(net),
                gt,
                str(handid),
                format_number(totalpot),
                format_number(rake),
                str(sitehandid),
            ]
        elif hand.gametype["base"] == "stud":
            third = " ".join(hand.holecards["THIRD"][hero][0]) + " " + " ".join(hand.holecards["THIRD"][hero][1])
            later_streets = []
            later_streets.extend(hand.holecards["FOURTH"][hero][0])
            later_streets.extend(hand.holecards["FIFTH"][hero][0])
            later_streets.extend(hand.holecards["SIXTH"][hero][0])
            later_streets.extend(hand.holecards["SEVENTH"][hero][0])
            if hero in getattr(hand, "sharedCard7Players", set()) and hand.sharedCard7:
                later_streets.append(hand.sharedCard7)

            pre_actions = hand.get_actions_short(hero, "THIRD")
            post_actions = ""
            if "F" not in pre_actions:
                post_actions = hand.get_actions_short_streets(
                    hero,
                    "FOURTH",
                    "FIFTH",
                    "SIXTH",
                    "SEVENTH",
                )

            log.debug(
                f"Stud hand details: Third: {third}, Later streets: {later_streets}",
            )

            row = [
                hand.getStakesAsString(),
                str(nbplayers),
                pos,
                third,
                pre_actions,
                " ".join(later_streets),
                post_actions,
                format_number(won),
                format_number(bet),
                format_number(net),
                gt,
                str(handid),
                format_number(totalpot),
                format_number(rake),
                str(sitehandid),
            ]
        elif hand.gametype["base"] == "draw":
            row = [
                hand.getStakesAsString(),
                str(nbplayers),
                pos,
                hand.join_holecards(hero, street="DEAL"),
                hand.get_actions_short(hero, "DEAL"),
                None,
                None,
                format_number(won),
                format_number(bet),
                format_number(net),
                gt,
                str(handid),
                format_number(totalpot),
                format_number(rake),
                str(sitehandid),
            ]

        numeric_sort_values = {
            self.colnum["Won"]: won,
            self.colnum["Bet"]: bet,
            self.colnum["Net"]: net,
            self.colnum["Total Pot"]: totalpot,
            self.colnum["Rake"]: rake,
        }

        modelrow = [QStandardItem(str(r)) for r in row]
        for index, item in enumerate(modelrow):
            item.setEditable(False)
            if index in (self.colnum["Street0"], self.colnum["Street1-4"]):
                cards = item.data(Qt.ItemDataRole.DisplayRole)
                item.setData(self.render_cards(cards), Qt.ItemDataRole.DecorationRole)
                item.setData("", Qt.ItemDataRole.DisplayRole)
                item.setData(cards, Qt.ItemDataRole.UserRole + 1)
                # Drawn as images over an empty text: copy the cards as text (#944).
                item.setData("".join(str(cards or "").split()), EXPORT_ROLE)
            if index in numeric_sort_values:
                item.setData(float(numeric_sort_values[index]), Qt.ItemDataRole.UserRole)
                # Copied as the amount, not the formatted text (#944).
                item.setData(raw_number(numeric_sort_values[index]), EXPORT_ROLE)
        log.debug(f"Row added to model: {row}")
        self.model.appendRow(modelrow)

    def copyHandToClipboard(self, checkState, hand) -> None:
        handText = StringIO()
        hand.writeHand(handText)
        QApplication.clipboard().setText(handText.getvalue())

    def contextMenu(self, event) -> None:
        index = self.view.currentIndex()
        m = QMenu()
        if index.row() >= 0:
            hand_id = int(index.sibling(index.row(), self.colnum["HandId"]).data())
            hand = self.hands[hand_id]
            copyAction = m.addAction(_("Copy hand history"))
            if copyAction is not None:
                copyAction.triggered.connect(partial(self.copyHandToClipboard, hand=hand))
            m.addSeparator()
            add_share_actions(m, hand, self)
            m.addSeparator()
            add_review_action(m, hand, self, fpdb_hand_id=hand_id, config=self.config)
            m.addSeparator()
        # The rows as a table: copy and CSV/TSV, like the other stats tables (#944).
        add_export_actions(m, self.view)
        # QContextMenuEvent has globalPos(), not globalPosition() (#938).
        m.exec(event.globalPos())

    def filter_cards_cb(self, card) -> None:
        if hasattr(self, "hands"):
            self.filterModel.invalidateFilter()

    def is_row_in_card_filter(self, rownum):
        """Returns true if the cards of the given row are in the card filter."""
        # Does work but all cards that should NOT be displayed have to be clicked.
        card_filter = self.filters.getCards()

        if not card_filter:
            return True

        hcs = self.model.data(
            self.model.index(rownum, self.colnum["Street0"]),
            Qt.ItemDataRole.UserRole + 1,
        ).split(" ")

        if "0x" in hcs:  # if cards are unknown return True
            return True

        gt = self.model.data(self.model.index(rownum, self.colnum["Game"]))

        if gt not in ("holdem", "omahahi", "omahahilo"):
            return True

        # Holdem: Compare the real start cards to the selected filter (ie. AhKh = AKs)
        value1 = Card.card_map[hcs[0][0]]
        value2 = Card.card_map[hcs[1][0]]
        idx = Card.twoStartCards(value1, hcs[0][1], value2, hcs[1][1])
        abbr = Card.twoStartCardString(idx)

        return card_filter.get(abbr, False)

    def row_activated(self, index) -> None:
        try:
            hand_id = int(index.sibling(index.row(), self.colnum["HandId"]).data())
            # The rows as the table shows them: its sort and card filter, like the Hand Viewer (#941).
            handlist = self.displayed_hand_ids()
            hand_index = handlist.index(hand_id)

            if getattr(self, "replayer", None) is not None and self.replayer.isVisible():
                self.replayer.handlist = handlist
                self._show_chip_series(self._chip_series(hand_id))
                self.replayer.play_hand(hand_index)
                self.replayer.raise_()
                self.replayer.activateWindow()
                return

            self.replayer = GuiReplayer.GuiReplayer(
                self.config,
                self.sql,
                self.main_window,
                handlist,
                db=self.db,
            )
            self.replayer.hand_changed.connect(self._select_hand_row)
            self.replayer.hand_changed.connect(self._follow_chip_graph)
            self.replayer.chip_graph_requested.connect(self.open_chip_graph)
            self._show_chip_series(self._chip_series(hand_id))
            self.replayer.play_hand(hand_index)
            self.replayer.raise_()
            self.replayer.activateWindow()
        except Exception as exc:
            log.exception("Unable to open hand replayer")
            QMessageBox.critical(self, "FPDB Replayer", f"Unable to open hand replayer:\n{exc}")

    def _chip_series(self, hand_id: int | None = None) -> ChipSeries | None:
        """The chip curves of the tournament of a hand (the one replayed by default).

        Only the hands the replayer can reach are plotted: those of that tournament
        that the table shows, so a click on the graph always finds its hand.
        """
        if hand_id is None and self.replayer is not None:
            hand_id = self.replayer.current_hand_id()
        active = self.hands.get(hand_id)
        if active is None:
            return None
        self._chip_tourney = (active.sitename, active.tourneyId)
        shown = set(self.displayed_hand_ids())
        same = {
            hid: hand
            for hid, hand in self.hands.items()
            if hid in shown and hand.tourneyId == active.tourneyId and hand.sitename == active.sitename
        }
        return build_chip_series(same, lambda hand: hand.hero or self.filters.get_hero_for_site(hand.sitename, hand))

    def _show_chip_series(self, series: ChipSeries | None) -> None:
        """Give the replayer its curves, and rebuild the full graph if the tournament changed."""
        self.replayer.set_chip_series(series)
        window = self.chip_graph_window
        if window is not None and window.series != series:
            self._close_chip_graph()
            if series is not None:
                self._open_chip_graph_window(series)

    def _close_chip_graph(self) -> None:
        window = self.chip_graph_window
        if window is not None:
            self.chip_graph_window = None
            window.close()

    def open_chip_graph(self) -> None:
        """Open the full chip graph, or bring the one already open to the front."""
        window = self.chip_graph_window
        if window is not None:
            window.showNormal()
            window.raise_()
            window.activateWindow()
            return
        series = self._chip_series()
        if series is None:
            QMessageBox.information(self, _("Chip graph"), _("No stack progression found for these hands."))
            return
        self._open_chip_graph_window(series)

    def _open_chip_graph_window(self, series: ChipSeries) -> None:
        window = ChipGraphWindow(series)
        window.hand_requested.connect(self._replay_hand_id)
        window.destroyed.connect(lambda *_: self._chip_graph_closed(window))
        self.chip_graph_window = window
        replayer = self.replayer
        if replayer is not None:
            window.set_active_hand(replayer.current_hand_id())
        window.show()

    def _chip_graph_closed(self, window: ChipGraphWindow) -> None:
        # A window replaced by a newer one is deleted later: it must not clear its successor.
        if self.chip_graph_window is window:
            self.chip_graph_window = None

    def _follow_chip_graph(self, hand_id: int) -> None:
        """Follow the replayer: new curves when it crosses into another tournament, then the cursor."""
        hand = self.hands.get(hand_id)
        if self.replayer is not None and hand is not None:
            if (hand.sitename, hand.tourneyId) != self._chip_tourney:
                self._show_chip_series(self._chip_series(hand_id))
        if self.chip_graph_window is not None:
            self.chip_graph_window.set_active_hand(hand_id)

    def _replay_hand_id(self, hand_id: int) -> None:
        """A click on the full graph: the replayer plays that hand."""
        replayer = self.replayer
        if replayer is None or hand_id not in replayer.handlist:
            return
        replayer.play_hand(list(replayer.handlist).index(hand_id))

    def displayed_hand_ids(self) -> list[int]:
        """The ids of the rows on screen, in the order shown."""
        column = self.colnum["HandId"]
        return [int(self.filterModel.index(row, column).data()) for row in range(self.filterModel.rowCount())]

    def _select_hand_row(self, hand_id: int) -> None:
        """Follow the replayer: select and show the row of the hand it is playing."""
        for row in range(self.filterModel.rowCount()):
            index = self.filterModel.index(row, self.colnum["HandId"])
            if index.data() == str(hand_id):
                # Follow vertically only: the columns stay where the user scrolled them.
                horizontal = self.view.horizontalScrollBar()
                position = horizontal.value()
                self.view.selectRow(row)
                # Qt does not scroll to a hidden column, and HandId can be hidden.
                for column in range(self.filterModel.columnCount()):
                    if not self.view.isColumnHidden(column):
                        self.view.scrollTo(self.filterModel.index(row, column))
                        break
                horizontal.setValue(position)
                return

    def _tourney_id_of(self, handid) -> Any:
        """The tournament a hand belongs to: the loader of a hand from the database leaves it unset (#1013)."""
        cursor = self.db.get_cursor()
        query = self.db.sql.query["handTourneyId"].replace("%s", self.db.sql.query["placeholder"])
        cursor.execute(query, (handid,))
        row = cursor.fetchone()
        return row[0] if row else None

    def importhand(self, handid=1):
        h = Hand.hand_factory(handid, self.config, self.db)
        if h is not None:
            h.tourneyId = self._tourney_id_of(handid)

        # Safely get the hero for this hand's sitename
        h.hero = self.filters.get_hero_for_site(h.sitename, h)
        if h.hero is None:
            log.warning(f"No hero found for site {h.sitename}")
        return h

    def render_cards(self, cardstring):
        card_width = 30
        card_height = 42
        if cardstring is None or cardstring == "":
            cardstring = "0x"
        cardstring = cardstring.replace("'", "")
        cardstring = cardstring.replace("[", "")
        cardstring = cardstring.replace("]", "")
        cardstring = cardstring.replace("'", "")
        cardstring = cardstring.replace(",", "")
        cards = [Card.encodeCard(c) for c in cardstring.split(" ")]
        n_cards = len(cards)

        pixbuf = QPixmap(card_width * n_cards, card_height)
        painter = QPainter(pixbuf)
        x = 0  # x coord where the next card starts in pixbuf
        for card in cards:
            painter.drawPixmap(x, 0, self.cardImages[card])
            x += card_width
        return pixbuf


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    # Launch the tournament hand viewer GUI like the original
    config = Configuration.Config()

    settings = {}

    settings.update(config.get_db_parameters())
    settings.update(config.get_import_parameters())
    settings.update(config.get_default_paths())

    from PySide6.QtWidgets import QMainWindow

    app = QApplication([])
    sql = SQL.Sql(db_server=settings["db-server"])
    main_window = QMainWindow()

    # create tour viewer
    tour_viewer = TourHandViewer(config, sql, main_window)

    main_window.setCentralWidget(tour_viewer)

    main_window.show()
    main_window.resize(1400, 800)
    app.exec()
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
