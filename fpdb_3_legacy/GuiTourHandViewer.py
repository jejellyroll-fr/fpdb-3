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
from decimal import Decimal
from functools import partial
from io import StringIO
from types import SimpleNamespace
from typing import Any

from PySide6.QtCore import QCoreApplication, QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QPainter, QPixmap, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import (
    SQL,
    Card,
    Configuration,
    Database,
    Deck,
    Filters,
    GuiReplayer,
    Hand,
    appearance_bus,
    deck_preferences,
    gui_empty_state,
)
from fpdb_3_legacy.analytics_query import escape_literal_percent
from fpdb_3_legacy.hand_annotation_actions import AnnotationActions
from fpdb_3_legacy.hand_annotation_metadata import shared_tag_ids
from fpdb_3_legacy.hand_bookmark_batch_ui import selected_hand_ids as selected_ids_of
from fpdb_3_legacy.hand_bookmark_filters import build_bookmark_clauses
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.hand_review_dialog import add_review_action
from fpdb_3_legacy.hand_review_filter import FILTER_ALL, ReviewFilterDraft
from fpdb_3_legacy.hand_share_dialog import add_share_actions
from fpdb_3_legacy.hand_viewer_annotations import AnnotationsColumn
from fpdb_3_legacy.hand_viewer_paging import HandCache, cache_limit
from fpdb_3_legacy.hand_viewer_selection import HandViewerSelectionDelegate, apply_hand_viewer_selection_style
from fpdb_3_legacy.hand_viewer_sort import SORTABLE, build_sort_keys, fetch_sort_rows, position_rank, sorted_hand_ids
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_number
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_chip_graph import ChipGraphWindow
from fpdb_3_legacy.replay_chip_series import ChipSeries, build_chip_series
from fpdb_3_legacy.report_layout import ReportLayout
from fpdb_3_legacy.review_filter_bar import ReviewStateBar
from fpdb_3_legacy.table_columns import ColumnLayout
from fpdb_3_legacy.table_export import EXPORT_ROLE, add_export_actions, install_copy_shortcut, raw_number
from fpdb_3_legacy.tag_widgets import ASSIGN, FILTER, TagPicker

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


#: Keep review annotations near the hand and result on a half-width screen (#976).
#: Saved layouts, including older width-only layouts, retain their order.
PREVIOUS_DEFAULT_COLUMN_ORDER = ("Stakes", "Pos", "Street0", "Net")
DEFAULT_COLUMN_ORDER = ("Stakes", "Annotations", *PREVIOUS_DEFAULT_COLUMN_ORDER[1:], "Game")


class TourHandViewer(QSplitter):
    def __init__(self, config, querylist, mainwin) -> None:
        QSplitter.__init__(self, mainwin)
        self.config = config
        self.main_window = mainwin
        self.sql = querylist
        self.replayer: Any = None
        self.all_handids: list[int] = []
        self._base_handids: list[int] = []
        self.hands = HandCache()
        self.page = 0
        self.page_size = 100
        self._loading_page = False
        self._sort_column: str | None = None
        self._sort_descending = False
        self.chip_graph_window: ChipGraphWindow | None = None
        self._chip_tourney: tuple[Any, Any] | None = None  # (site, tournament) of the curves on screen
        self._chip_hands: frozenset[int] = frozenset()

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

        self.deck_instance = Deck.Deck(
            self.config, **deck_preferences.deck_kwargs(self.config, deck_preferences.TOUR_HAND_VIEWER, 30, 42)
        )
        self.cardImages = self.init_card_images()
        # Configure → Cards and table redraws this list and its preview in place (#1820).
        appearance_bus.subscribe(self.appearance_changed)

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
            "Annotations": 15,
        }
        self.view = QTableView()
        self.view.setItemDelegate(HandViewerSelectionDelegate(self.view))
        self.view.setSelectionBehavior(QTableView.SelectRows)
        # The review filter and the tag pickers: the cash viewer's components, held by
        # this viewer rather than copied (#976). They sit above the results, where a
        # person changing the population expects to find them.
        self.review_filter = ReviewFilterDraft()
        self.review_bar = ReviewStateBar(state=FILTER_ALL)
        self.review_bar.stateChanged.connect(self._review_state_chosen)
        self.flag_tags = TagPicker(mode=FILTER, label=_("Tags"))
        self.flag_tags.setToolTip(_("Filter: favorite hands by tag"))
        self.flag_tags.setAccessibleName(_("Tag filter"))
        self.flag_tags.aboutToOpen.connect(self._refresh_tag_filter)
        self.flag_tags.tagToggled.connect(self._tag_filter_toggled)
        self.flag_tags.modeChanged.connect(self._set_tag_mode)
        self.flag_tags.clearRequested.connect(self._clear_tag_filter)
        self.flag_tags.manageRequested.connect(self.manage_tags)
        self.flag_tags.popupOpenChanged.connect(self._tag_filter_popup_changed)
        self.row_tags = TagPicker(mode=ASSIGN, label=_("Tags of this hand"), compact=True)
        self.row_tags.setToolTip(_("Tag the hands selected here, or the hand this menu was opened on"))
        self.row_tags.setAccessibleName(_("Tags of the selected hands"))
        self.row_tags.setEnabled(False)
        self.row_tags.aboutToOpen.connect(self._refresh_row_tags)
        self.row_tags.tagToggled.connect(self._assign_tag_to_targets)
        self.row_tags.clearRequested.connect(self._clear_tags_of_targets)
        self.row_tags.manageRequested.connect(self.manage_tags)
        self.row_tags.createRequested.connect(self._create_tag_for_targets)
        self.row_tags.popupOpenChanged.connect(self._tag_popup_changed)
        self._pending_tag_hands: list[int] | None = None
        # A tag set while the list is open can change who matches the filter; the hands
        # are read again once the list closes, because a reload takes the list with it.
        self._population_due = False
        # The quick filters go under the results, as they do in the cash viewer, so the
        # results keep starting one layout spacing below the applied-filter bar (#1086).
        quick_filters = self._quick_filters()
        self.handsVBox.addWidget(quick_filters)
        self.model = QStandardItemModel(0, len(self.colnum), self.view)
        self.filterModel = QSortFilterProxyModel()
        self.filterModel.setSourceModel(self.model)
        self.filterModel.setSortRole(Qt.ItemDataRole.UserRole)

        self.view.setModel(self.filterModel)
        apply_hand_viewer_selection_style(self.view)
        self.view.verticalHeader().hide()
        # The annotations of the hands: the cash viewer's column, over this viewer's own
        # model and query, with the star always in it -- a tournament hand has no Flags
        # column to carry one (#976).
        self.annotation_column = AnnotationsColumn(
            self.model, self.colnum, lambda: self.db, star_in_flags=lambda: False
        )
        self.annotations = AnnotationActions(self)
        self.view.selectionModel().selectionChanged.connect(self._annotation_selection_changed)

        self.model.setHorizontalHeaderLabels(
            [
                _("Stakes"),
                _("Nb Players"),
                _("Position"),
                _("Hands"),
                _("Preflop Action"),
                _("Board"),
                _("Postflop Action"),
                _("Won"),
                _("Bet"),
                _("Net"),
                _("Game"),
                _("HandId"),
                _("Total Pot"),
                _("Rake"),
                _("SiteHandId"),
                _("Annotations"),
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
            default_order=DEFAULT_COLUMN_ORDER,
            previous_default_order=PREVIOUS_DEFAULT_COLUMN_ORDER,
        )
        self._columns.install_header_menu()
        self._columns.restore()
        self._columns.fit()
        install_copy_shortcut(self.view)
        self.view.setSortingEnabled(False)
        header = self.view.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.sectionClicked.connect(self._sort_page_population)
        from fpdb_3_legacy.hand_preview import HandListPane

        self.hand_list_pane = HandListPane(self)
        self.report_layout.set_results(self.hand_list_pane)
        self.handsVBox.removeWidget(quick_filters)
        self.handsVBox.addWidget(quick_filters)
        pager = QHBoxLayout()
        self.prev_page_button = QPushButton(_("◀ Prev"))
        self.next_page_button = QPushButton(_("Next ▶"))
        self.page_label = QLabel()
        self.prev_page_button.clicked.connect(lambda: self._show_tourney_page(self.page - 1))
        self.next_page_button.clicked.connect(lambda: self._show_tourney_page(self.page + 1))
        pager.addWidget(self.prev_page_button)
        pager.addWidget(self.next_page_button)
        pager.addWidget(self.page_label)
        pager.addStretch()
        self.handsVBox.addLayout(pager)
        self._update_tourney_pager()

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
        elif getattr(self, "_last_load_failed", False):
            self.filters.mark_failed(request)
        else:
            self.filters.mark_cancelled(request)

    def get_hand_ids_from_date_range(self, start, end):
        q = self.db.sql.query["tourneyHandsInRangeSessionFilter"]
        q = q.replace("<datetest>", "between '" + start + "' and '" + end + "'")

        # Apply filters
        q = self.filters.replace_placeholders_with_filter_values(q)

        # The review filter narrows the population here, before a single row is built:
        # what the query describes is what is shown, not what a page happened to hold.
        placeholder = getattr(self.db.sql, "query", {}).get("placeholder", "%s")
        clauses, params = build_bookmark_clauses(self._favorite_filter_values(), placeholder)
        if clauses:
            q = q + " AND " + " AND ".join(clauses)
        q = escape_literal_percent(q, placeholder)

        c = self.db.get_cursor()
        if params:
            c.execute(q, params)
        else:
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
        """Load the population and reconstruct only its first page."""
        self._last_load_failed = False
        if self._loading_page:
            return False
        base_ids = self._ordered_tourney_ids(list(dict.fromkeys(handids)))
        if base_ids is None:
            self._last_load_failed = True
            return False
        handids = self._filter_tourney_cards(base_ids)
        if handids is None:
            self._last_load_failed = True
            return False
        if len(handids) == 0:
            self._base_handids = base_ids
            self.all_handids, self.hands, self.page = [], HandCache(), 0
            self.model.removeRows(0, self.model.rowCount())
            self._close_chip_graph()
            self._update_tourney_pager()
            if not base_ids:
                gui_empty_state.show_no_data(
                    self,
                    context="Tournament hand viewer",
                    db=self.db,
                    tables=("Hands", "Tourneys"),
                )
            return True  # an empty population is an answer about these filters
        loaded = self._show_tourney_page(0, handids=handids, cache=HandCache())
        if loaded:
            self._base_handids = base_ids
        return loaded

    def _filter_tourney_cards(self, handids: list[int]) -> list[int] | None:
        """Apply the starting-card selection to the whole population before paging."""
        selected = self.filters.getCards()
        if not selected or not handids:
            return handids
        sql = self.db.sql.query
        cursor = self.db.get_cursor()
        try:
            rows = fetch_sort_rows(cursor, sql["handViewerStartingCardRows"], sql.get("placeholder", "%s"), handids)
            result = []
            for handid in handids:
                seats = rows.get(handid, [])
                if not seats:
                    continue
                category, site = seats[0][1:3]
                hand = SimpleNamespace(sitename=site, players=[[None, row[3]] for row in seats])
                hero = self.filters.get_hero_for_site(site, hand)
                mine = next((row for row in seats if row[3] == hero), None)
                if mine is None:
                    continue
                if category not in ("holdem", "omahahi", "omahahilo") or not mine[4] or not mine[5]:
                    result.append(handid)
                    continue
                first, second = (Card.valueSuitFromCard(int(value)) for value in mine[4:6])
                if not first or not second:
                    result.append(handid)
                    continue
                index = Card.twoStartCards(Card.card_map[first[0]], first[1], Card.card_map[second[0]], second[1])
                if selected.get(Card.twoStartCardString(index), False):
                    result.append(handid)
            return result
        except Exception:  # noqa: BLE001 - retain the displayed population on read failure
            log.exception("Tournament Hand Viewer could not filter starting cards")
            return None
        finally:
            cursor.close()
            with contextlib.suppress(Exception):
                self.db.rollback()

    def _show_tourney_page(self, page: int, *, handids=None, cache=None) -> bool:
        """Keep the previous page intact until the requested page is ready."""
        ids = self.all_handids if handids is None else handids
        if self._loading_page or page < 0 or page * self.page_size >= len(ids):
            return False
        cache = self.hands if cache is None else cache
        page_ids = ids[page * self.page_size : (page + 1) * self.page_size]
        aborted = False
        loaded = []
        progress = QProgressDialog(_("Loading hands"), _("Abort"), 0, len(page_ids), self)
        progress.setValue(0)
        progress.show()
        self._loading_page = True
        try:
            for idx, handid in enumerate(page_ids):
                if progress.wasCanceled():
                    aborted = True
                    break
                if handid not in cache:
                    cache[handid] = self.importhand(handid)
                else:
                    cache.touch(handid)
                loaded.append((handid, cache[handid]))
                progress.setValue(idx + 1)
                if idx % 10 == 0:
                    QCoreApplication.processEvents()
            aborted = aborted or progress.wasCanceled()
        finally:
            self._loading_page = False
            progress.close()
        if aborted:
            cache.trim(cache_limit(self.page_size), keep=self.displayed_hand_ids())
            return False
        prepared = self._prepare_tourney_page(page_ids, loaded)
        if prepared is None:
            cache.trim(cache_limit(self.page_size), keep=self.displayed_hand_ids())
            return False
        if handids is not None:
            self._close_chip_graph()
        if self._sort_column is not None and self._sort_column not in SORTABLE:
            self._sort_column, self._sort_descending = None, False
            self.view.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.all_handids, self.hands, self.page = ids, cache, page
        cache.trim(cache_limit(self.page_size), keep=page_ids)
        self.filterModel.sort(-1)
        self.model.removeRows(0, self.model.rowCount())
        self._say_what_the_targets_carry()
        for row in prepared:
            self.model.appendRow(row)
        self._fit_columns()
        self._update_tourney_pager()
        return True

    def _prepare_tourney_page(self, page_ids, loaded):
        """Prepare rows before changing the displayed population."""
        try:
            self.annotation_column.load(page_ids)
            return [row for handid, hand in loaded if (row := self._prepare_hand_row(handid, hand)) is not None]
        except Exception:  # noqa: BLE001 - preserve the displayed page on preparation failure
            log.exception("Tournament Hand Viewer could not prepare the requested page")
            self._last_load_failed = True
            return None

    def _update_tourney_pager(self) -> None:
        pages = max(1, (len(self.all_handids) + self.page_size - 1) // self.page_size)
        page_label = _("Page")
        self.page_label.setText(f"{page_label} {self.page + 1}/{pages} · {len(self.all_handids)}")
        self.prev_page_button.setEnabled(self.page > 0)
        self.next_page_button.setEnabled(self.page + 1 < pages)

    def _ordered_tourney_ids(self, handids: list[int]) -> list[int] | None:
        column = self._sort_column
        if column is None or column not in SORTABLE or not handids:
            return handids
        if column == "HandId":
            return sorted(handids, reverse=self._sort_descending)
        sql = self.db.sql.query
        cursor = self.db.get_cursor()
        try:
            rows = fetch_sort_rows(cursor, sql["handViewerSortRows"], sql.get("placeholder", "%s"), handids)
            keys = build_sort_keys(rows, lambda _id, hand: self.filters.get_hero_for_site(hand.sitename, hand))
        except Exception:  # noqa: BLE001 - keep the displayed page if sorting fails
            log.exception("Tournament Hand Viewer could not read sort values")
            return None
        finally:
            cursor.close()
            with contextlib.suppress(Exception):
                self.db.rollback()
        return sorted_hand_ids(handids, keys, column, self._sort_descending)

    def _sort_page_population(self, index: int) -> None:
        # Qt can change the indicator before sectionClicked is delivered.
        committed_index = self.colnum.get(self._sort_column, -1)
        committed_order = Qt.SortOrder.DescendingOrder if self._sort_descending else Qt.SortOrder.AscendingOrder
        self.view.horizontalHeader().setSortIndicator(committed_index, committed_order)
        if self._loading_page:
            return
        column = next((name for name, value in self.colnum.items() if value == index), None)
        if column is None or not self.all_handids:
            return
        if column not in SORTABLE:
            descending = self._sort_column == column and not self._sort_descending
            self._sort_column, self._sort_descending = column, descending
            order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
            self.filterModel.sort(index, order)
            self.view.horizontalHeader().setSortIndicator(index, order)
            self.page_label.setText(self.page_label.text() + " · " + _("Current page sorted"))
            return
        selected = self.view.currentIndex().siblingAtColumn(self.colnum["HandId"]).data()
        previous_sort = self._sort_column, self._sort_descending
        self._sort_descending = self._sort_column == column and not self._sort_descending
        self._sort_column = column
        applied = False
        try:
            base_ids = self._ordered_tourney_ids(list(self._base_handids))
            if base_ids is None:
                return
            ids = self._filter_tourney_cards(base_ids)
            if not ids:
                return
            page = ids.index(int(selected)) // self.page_size if selected and int(selected) in ids else 0
            if not self._show_tourney_page(page, handids=ids, cache=self.hands):
                return
            applied = True
            self._base_handids = base_ids
            order = Qt.SortOrder.DescendingOrder if self._sort_descending else Qt.SortOrder.AscendingOrder
            self.view.horizontalHeader().setSortIndicator(index, order)
            if selected:
                self._select_hand_row(int(selected))
        finally:
            if not applied:
                self._sort_column, self._sort_descending = previous_sort

    def _quick_filters(self) -> QScrollArea:
        """The review filter and the tag pickers, in a row that scrolls when it cannot fit.

        The same row and the same rule as the cash viewer (#976): every control holds the
        width its own text needs, and the row scrolls sideways rather than shaving one
        below a legible value. It sits under the results, where the cash viewer keeps
        its quick filters, so the results still start one layout spacing below the
        applied-filter bar (#1086) instead of below a second bar of controls.
        """
        row = QWidget()
        row.setObjectName("tourHandViewerQuickRow")
        quick = QHBoxLayout()
        quick.setContentsMargins(0, 0, 0, 0)
        quick.addWidget(self.review_bar)
        quick.addWidget(self.flag_tags)
        quick.addWidget(self.row_tags)
        quick.addStretch(1)
        row.setLayout(quick)
        row.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        scroll = QScrollArea()
        scroll.setObjectName("tourHandViewerQuickFilters")
        scroll.setWidget(row)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        # Keep each picker fully reachable. The review buttons can scroll individually.
        scroll.setMinimumWidth(
            max(max(widget.sizeHint().width(), widget.minimumWidth()) for widget in (self.flag_tags, self.row_tags))
        )
        # A visible horizontal scrollbar takes height from the viewport. Keep
        # the full control row visible when the pane is narrow.
        horizontal_scrollbar = scroll.horizontalScrollBar()

        def fit_scroll_height(minimum: int, maximum: int) -> None:
            extra = horizontal_scrollbar.sizeHint().height() if maximum > minimum else 0
            scroll.setFixedHeight(row.sizeHint().height() + extra)

        horizontal_scrollbar.rangeChanged.connect(fit_scroll_height)
        fit_scroll_height(horizontal_scrollbar.minimum(), horizontal_scrollbar.maximum())
        return scroll

    def _fit_columns(self) -> None:
        """Fit the columns to the hands, keeping the widths the user set (#944)."""
        columns = getattr(self, "_columns", None)
        if columns is not None:
            columns.fit()
        else:
            self.view.resizeColumnsToContents()

    def addHandRow(self, handid, hand) -> None:
        row = self._prepare_hand_row(handid, hand)
        if row is not None:
            self.model.appendRow(row)

    def _prepare_hand_row(self, handid, hand):
        hero = hand.hero or self.filters.get_hero_for_site(hand.sitename, hand)
        if not hero:
            log.warning(f"Hero not found for site: {hand.sitename}")
            return None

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

        # Qt compares strings lexically. Encode numeric identifiers without
        # narrowing large room IDs to a Qt integer.
        site_id = str(sitehandid)
        site_sort = f"0{int(site_id):040d}" if site_id.isdecimal() else f"1{site_id}"
        small_blind = Decimal(str(getattr(hand, "sb", 0) or 0))
        big_blind = Decimal(str(getattr(hand, "bb", 0) or 0))
        sort_values = {
            self.colnum["HandId"]: f"{int(handid):040d}",
            self.colnum["SiteHandNo"]: site_sort,
            self.colnum["Players"]: nbplayers,
            self.colnum["Pos"]: position_rank(pos),
            self.colnum["Stakes"]: f"{big_blind:030.10f}/{small_blind:030.10f}",
        }
        modelrow = [QStandardItem(str(r)) for r in row]
        for index, item in enumerate(modelrow):
            item.setEditable(False)
            # The proxy sorts on UserRole. Supply a value for every ordinary
            # cell, including numeric hand IDs, before overriding amounts.
            item.setData(sort_values.get(index, str(row[index] or "")), Qt.ItemDataRole.UserRole)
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
        # The Annotations cell, from the metadata the population read in advance.
        modelrow.append(self.annotation_column.item(handid))
        return modelrow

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
            self._add_annotation_actions(m, hand_id, event.globalPos())
            m.addSeparator()
        # The rows as a table: copy and CSV/TSV, like the other stats tables (#944).
        add_export_actions(m, self.view)
        # QContextMenuEvent has globalPos(), not globalPosition() (#938).
        m.exec(event.globalPos())

    def filter_cards_cb(self, card) -> None:
        if getattr(self, "_base_handids", None):
            self.reload_hands(self._base_handids)
        elif hasattr(self, "filterModel"):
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

    def row_activated(self, index, *, preview_position=None) -> None:
        try:
            hand_id = int(index.sibling(index.row(), self.colnum["HandId"]).data())
            # The rows as the table shows them: its sort and card filter, like the Hand Viewer (#941).
            handlist = self._replay_population()
            hand_index = handlist.index(hand_id)

            if getattr(self, "replayer", None) is not None and self.replayer.isVisible():
                self.replayer.handlist = handlist
                self._show_chip_series(self._chip_series(hand_id))
                if preview_position is None:
                    self.replayer.play_hand(hand_index)
                else:
                    self.replayer.play_hand(hand_index, preview_position=preview_position)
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
            # A favourite, a tag, a note or a review status edited in the replayer is
            # the same annotation this viewer draws and filters by (#1167).
            self.replayer.annotations_changed.connect(self._on_annotations_changed)
            self._show_chip_series(self._chip_series(hand_id))
            if preview_position is None:
                self.replayer.play_hand(hand_index)
            else:
                self.replayer.play_hand(hand_index, preview_position=preview_position)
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
        shown = frozenset(self.displayed_hand_ids())
        self._chip_hands = shown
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
        """Follow the replayer across tournaments and page boundaries."""
        hand = self.hands.get(hand_id)
        if self.replayer is not None and hand is not None:
            if ((hand.sitename, hand.tourneyId) != self._chip_tourney
                    or frozenset(self.displayed_hand_ids()) != self._chip_hands):
                self._show_chip_series(self._chip_series(hand_id))
        if self.chip_graph_window is not None:
            self.chip_graph_window.set_active_hand(hand_id)

    def _replay_hand_id(self, hand_id: int) -> None:
        """A click on the full graph: the replayer plays that hand, in the order shown.

        The replayer's list is the table's own order -- its sort and its card filter --
        so the hand before and the hand after in the table are the ones Up and Down
        reach, exactly as in the cash Hand Viewer (#941, #976).
        """
        replayer = self.replayer
        if replayer is None:
            return
        displayed = self._replay_population()
        if hand_id not in displayed:
            return
        replayer.handlist = displayed
        replayer.play_hand(displayed.index(hand_id))

    def _replay_population(self) -> list[int]:
        """Follow the globally filtered order, including hands on other pages."""
        displayed = self.displayed_hand_ids()
        if not self.all_handids:
            return displayed
        ids = list(self.all_handids)
        start = self.page * self.page_size
        end = min(start + self.page_size, len(ids))
        if set(displayed) == set(ids[start:end]):
            ids[start:end] = displayed
        return ids

    def displayed_hand_ids(self) -> list[int]:
        """The ids of the rows on screen, in the order shown."""
        column = self.colnum["HandId"]
        return [int(self.filterModel.index(row, column).data()) for row in range(self.filterModel.rowCount())]

    # -- the review filter and the annotations (#976, shared with the cash viewer) --
    def selected_hand_ids(self) -> list[int]:
        """The hands of the rows selected in the table, in the order shown."""
        return [int(hand_id) for hand_id in selected_ids_of(self)]

    def _favorite_filter_values(self) -> dict[str, Any]:
        """The applied review filter, as the values ``build_bookmark_clauses`` reads."""
        return self.review_filter.applied.bookmark_values()

    def _review_state_chosen(self, state: str) -> None:
        """One of the four states was chosen: one choice, applied and read at once."""
        self.review_filter.edit_state(state)
        self._apply_review_filter()

    def _refresh_tag_filter(self) -> None:
        """Read the catalogue once, when the filter opens, and mark what it filters by."""
        self.flag_tags.set_catalog(self._catalogue(), sorted(self.review_filter.draft.tag_ids))
        self.flag_tags.set_tag_mode(self.review_filter.draft.tag_mode)

    def _tag_filter_toggled(self, tag_id: int, checked: bool) -> None:
        """A tick edits the draft: the population is read when the list closes (#951)."""
        chosen = set(self.review_filter.draft.tag_ids)
        if checked:
            chosen.add(int(tag_id))
        else:
            chosen.discard(int(tag_id))
        self.review_filter.edit_tags(sorted(chosen))
        self._relabel_tag_filter()

    def _set_tag_mode(self, mode: str, _checked: bool = False) -> None:
        """A hand matches any one of the selected tags, or every one of them."""
        self.review_filter.edit_mode(mode)

    def _clear_tag_filter(self) -> None:
        """Drop every selected tag at once: an explicit action, applied immediately."""
        if not self.review_filter.draft.tag_ids:
            return
        self.review_filter.edit_tags(())
        self.flag_tags.set_assigned(())
        self._relabel_tag_filter()
        self._apply_review_filter()

    def _tag_filter_popup_changed(self, open_: bool) -> None:
        """The list left the screen: what was ticked in it becomes the filter."""
        if not open_:
            self._apply_review_filter()

    def _relabel_tag_filter(self) -> None:
        """Say the draft in the picker's own summary, which is what a reader sees next."""
        self.flag_tags.set_assigned(sorted(self.review_filter.draft.tag_ids))

    def _apply_review_filter(self) -> None:
        """Read the population again for the filter that was applied, once."""
        if self.review_filter.apply() is None:
            return
        self.loadHands(None)

    def _catalogue(self) -> list[Any]:
        """The tags the pickers offer, or none when the catalogue cannot be read."""
        try:
            return HandBookmarkRepository(self.db).list_tags()
        except Exception:  # noqa: BLE001 - the list just opens empty
            log.exception("Could not read the tags")
            self.db.rollback()
            return []

    # -- the hooks the shared annotation actions read ----------------------
    def _annotation_targets(self) -> list[int]:
        """The hands the row picker acts on: those a menu named, else the selection."""
        pending = self._pending_tag_hands
        return list(pending) if pending else self.selected_hand_ids()

    def _annotation_selection(self) -> list[int]:
        """The hands an explicit selection names, in the order they are shown."""
        return self.selected_hand_ids()

    def _annotation_refreshed(self, hands: list[int]) -> None:
        """Re-read and repaint the rows an annotation edit touched."""
        self.annotation_column.refresh(hands)
        self._say_what_the_targets_carry()

    def _on_annotations_changed(self, hand_id: int) -> None:
        """The replayer's review pane changed ``hand_id``: re-read that hand's annotations."""
        self._annotation_refreshed([int(hand_id)])
        self._annotation_population_changed()

    def _annotation_population_changed(self) -> None:
        """The edit can change who matches the review filter: read the hands again.

        While the tag list is open the reload waits for it to close.
        """
        if self.row_tags.popup_open:
            self._population_due = True
            return
        if self.review_filter.applied.narrowing:
            self.loadHands(None)

    def _annotation_status(self, text: str) -> None:
        """This viewer has no status line of its own; the log keeps the trace."""
        log.info("%s", text)

    def _annotation_open_tags(self, hands: list[int], anchor: Any = None) -> None:
        """Open the shared picker on ``hands``, at the point a menu was opened on."""
        self._pending_tag_hands = [int(hand_id) for hand_id in hands] or None
        self._annotation_selection_changed()
        QTimer.singleShot(0, partial(self.row_tags.show_popup, anchor))

    def _annotation_selection_changed(self, *_args: Any) -> None:
        """Follow the selection: the row picker is live when hands are, and says what they carry."""
        # The targets, not the selection alone: disabling the control would disable the
        # list a menu opened on an unselected hand.
        self.row_tags.setEnabled(bool(self._annotation_targets()))
        self._say_what_the_targets_carry()

    def _say_what_the_targets_carry(self) -> None:
        """Mark the tags every target carries, from the metadata the column holds."""
        self.row_tags.set_assigned(
            shared_tag_ids([self.annotation_column.tag_ids(hand_id) for hand_id in self._annotation_targets()])
        )

    def _refresh_row_tags(self) -> None:
        """Read the catalogue once, when the picker opens, and mark what the hands carry."""
        tags = self._catalogue()
        self.row_tags.set_catalog(
            tags, shared_tag_ids([self.annotation_column.tag_ids(hand_id) for hand_id in self._annotation_targets()])
        )

    def _assign_tag_to_targets(self, tag_id: int, checked: bool) -> None:
        """Add or remove one tag on every hand the control acts on."""
        self.annotations.assign_tag(tag_id, checked)

    def _create_tag_for_targets(self, name: str) -> None:
        """Create the tag typed in the picker and put it on the hands the control acts on."""
        self.annotations.create_tag(name)

    def _clear_tags_of_targets(self) -> None:
        """Remove every tag from the hands the control acts on; the favorites stay."""
        self.annotations.clear_tags()

    def manage_tags(self) -> None:
        """Open the tag list; the catalogue, the rows and the filter follow the edit.

        A rename or a deletion changes what the rows say without changing which hands
        match, so the page's metadata is read again -- repainting the cached copy would
        keep the old name on screen. A tag the filter still names is dropped: deleting
        it must not leave the population query asking for a tag that is gone (#1167).
        """
        self.annotations.manage_tags(self._refresh_tag_filter)
        filter_changed = self._forget_deleted_tags()
        self._reload_page_annotations()
        self._refresh_tag_filter()
        if filter_changed:
            self.loadHands(None)

    def _forget_deleted_tags(self) -> bool:
        """Drop the tags the catalogue no longer has from the applied and draft filters."""
        try:
            known = {tag.id for tag in HandBookmarkRepository(self.db).list_tags()}
        except Exception:  # noqa: BLE001 - keep the filter as it is
            log.exception("Could not read the tags")
            self.db.rollback()
            return False
        changed = self.review_filter.discard_missing_tags(known)
        self._relabel_tag_filter()
        return changed

    def _reload_page_annotations(self) -> None:
        """Read this page's annotations again and repaint it, after a catalogue edit."""
        self.annotation_column.reload_page(self.displayed_hand_ids())

    def _tag_popup_changed(self, open_: bool) -> None:
        """Keep the hands the list was opened for until it leaves the screen."""
        self._pending_tag_hands = (self._annotation_targets() or None) if open_ else None
        self._annotation_selection_changed()
        if not open_ and self._population_due:
            self._population_due = False
            QTimer.singleShot(0, self._annotation_population_changed)

    def _add_annotation_actions(self, menu: QMenu, hand_id: int, anchor: Any = None) -> None:
        """The tag, note and review entries, the same ones the cash viewer offers."""
        self.annotations.add_to_menu(menu, hand_id, anchor)

    def _select_hand_row(self, hand_id: int) -> None:
        """Follow the replayer: select and show the row of the hand it is playing."""
        if hand_id in self.all_handids:
            page = self.all_handids.index(hand_id) // self.page_size
            if page != self.page and not self._show_tourney_page(page):
                return
        for row in range(self.filterModel.rowCount()):
            index = self.filterModel.index(row, self.colnum["HandId"])
            if index.data() == str(hand_id):
                # Follow vertically only: the columns stay where the user scrolled them.
                horizontal = self.view.horizontalScrollBar()
                position = horizontal.value()
                # Avoid clearing the same row while opening its replay. The
                # preview listens to selection changes and would lose its frame.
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

    def appearance_changed(self, change) -> None:
        """Redraw the list and its preview with the cards just saved (#1820)."""
        from fpdb_3_legacy.hand_preview import follow_appearance  # noqa: PLC0415  # hand_preview imports GuiReplayer

        follow_appearance(self, deck_preferences.TOUR_HAND_VIEWER, change)

    def rerender_card_cells(self) -> None:
        """Draw every card cell again with ``cardImages``, in place: rows, sort and selection stay."""
        for row in range(self.model.rowCount()):
            for column in (self.colnum["Street0"], self.colnum["Street1-4"]):
                item = self.model.item(row, column)
                if item is not None:
                    item.setData(
                        self.render_cards(item.data(Qt.ItemDataRole.UserRole + 1)), Qt.ItemDataRole.DecorationRole
                    )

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
        pixbuf.fill(Qt.GlobalColor.transparent)  # #1184: deterministic pixels under the card margins
        painter = QPainter(pixbuf)
        x = 0  # x coord where the next card starts in pixbuf
        for card in cards:
            painter.drawPixmap(x, 0, self.cardImages[card])
            x += card_width
        painter.end()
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
