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
from collections.abc import Mapping
from decimal import Decimal
from functools import partial
from io import StringIO
from typing import Any

from PySide6.QtCore import QCoreApplication, QPoint, QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDoubleValidator,
    QIntValidator,
    QPainter,
    QPixmap,
    QStandardItem,
    QStandardItemModel,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
from fpdb_3_legacy.annotation_cell import FAVORITE_MARK
from fpdb_3_legacy.cell_colors import set_muted, set_tint, set_tone
from fpdb_3_legacy.config_gui import HAND_VIEWER_PAGE_SIZES
from fpdb_3_legacy.filter_row import ResponsiveButtons, ResponsiveFormGroup, WrappingButton
from fpdb_3_legacy.hand_annotation_actions import AnnotationActions
from fpdb_3_legacy.hand_annotation_metadata import shared_tag_ids
from fpdb_3_legacy.hand_bookmark_batch_ui import add_batch_actions
from fpdb_3_legacy.hand_bookmark_filters import (
    REVIEW_ALL,
    build_bookmark_clauses,
)
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.hand_review_dialog import add_batch_review_action, add_review_action
from fpdb_3_legacy.hand_review_filter import ReviewFilterDraft
from fpdb_3_legacy.hand_share_dialog import add_share_actions
from fpdb_3_legacy.hand_viewer_annotations import AnnotationsColumn
from fpdb_3_legacy.hand_viewer_filters import build_filter_clauses, required_analytics_subsystems
from fpdb_3_legacy.hand_viewer_paging import HandCache, cache_limit, hand_positions, locate_hand, search_numbers
from fpdb_3_legacy.hand_viewer_selection import HandViewerSelectionDelegate, apply_hand_viewer_selection_style
from fpdb_3_legacy.hand_viewer_sort import SORTABLE, SortKeys, build_sort_keys, fetch_sort_rows, sorted_hand_ids
from fpdb_3_legacy.holdem_classes import RANKS, grid_labels
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency, format_number, format_utc_datetime
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.report_layout import ReportLayout
from fpdb_3_legacy.review_filter_bar import ReviewStateBar
from fpdb_3_legacy.table_columns import ColumnLayout
from fpdb_3_legacy.table_export import EXPORT_ROLE, add_export_actions, install_copy_shortcut, raw_number
from fpdb_3_legacy.tag_widgets import ASSIGN, FILTER, TagPicker
from fpdb_3_legacy.work_priority import interactive_work

log = get_logger("gui_hand_viewer")

#: The amber of the Flags column, before it is made to read on the theme's rows.
FLAGS_COLOR = "#ffd34d"

#: How much of the theme's gain or loss colour a hand's row takes, out of 1: a hint
#: under the whole row, where the Won and Net cells already say it in full.
ROW_TINT = 0.12

#: The quick flag check boxes and the WHERE condition each one adds, in order.
#: wentAllIn, sawShowdown and runItTwice are BOOLEAN on PostgreSQL, which
#: rejects ``= 1`` ("operator does not exist: boolean = integer"), so the
#: filter raised and the list stayed as it was (#656). ``IS TRUE`` reads them
#: on every backend, as the review filters in hand_viewer_filters do.
QUICK_FLAG_CONDITIONS = (
    # RIT only: a bomb-pot double board also stores multiple boards but is
    # not "run it twice", so exclude it here.
    ("flagRunItTwice", "h.runItTwice IS TRUE AND h.bombPot = 0"),
    ("flagAllIn", "hp.wentAllIn IS TRUE"),
    ("flagShowdown", "hp.sawShowdown IS TRUE"),
    ("flagCashout", "EXISTS (SELECT 1 FROM HandsCashout hco WHERE hco.handId = h.id)"),
    ("flagBombPot", "h.bombPot > 0"),
    # In FPDB a true double-board hand is a bomb pot with two stored boards.
    # A shared-flop run-it-twice also has two Boards rows, but is deliberately
    # excluded from this filter.
    ("flagDoubleBoard", "h.bombPot > 0 AND (SELECT COUNT(*) FROM Boards b WHERE b.handId = h.id) >= 2"),
)

#: What the table shows first until the user moves a column: the hand and its result fit
#: next to the filters on half a 1920 px screen (#1378). The others follow in their order.
DEFAULT_COLUMN_ORDER = ("Date", "Stakes", "Pos", "Street0", "Net")


class StartingHandPickerDialog(QDialog):
    """A multi-select 13x13 Hold'em class picker with common shortcuts."""

    def __init__(self, selected: set[str] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Starting-hand range"))
        self._buttons: dict[str, QPushButton] = {}
        self._selected = set(selected or ())
        layout = QVBoxLayout(self)
        shortcuts = QHBoxLayout()
        for label, predicate in (
            (_("Pairs"), lambda hand: len(hand) == 2),
            (_("Suited"), lambda hand: hand.endswith("s")),
            (_("Offsuit"), lambda hand: hand.endswith("o")),
            (_("Broadway"), lambda hand: hand[0] in "AKQJT" and hand[1] in "AKQJT"),
        ):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, match=predicate: self._select_matching(match))
            shortcuts.addWidget(button)
        clear = QPushButton(_("Clear"))
        clear.clicked.connect(lambda: self._select_matching(lambda _hand: False))
        shortcuts.addWidget(clear)
        invert = QPushButton(_("Invert"))
        invert.clicked.connect(self._invert)
        shortcuts.addWidget(invert)
        layout.addLayout(shortcuts)

        grid = QGridLayout()
        grid.setSpacing(2)
        grid.addWidget(QLabel(""), 0, 0)
        for column, rank in enumerate(RANKS, start=1):
            grid.addWidget(QLabel(rank), 0, column)
            grid.addWidget(QLabel(rank), column, 0)
        for row, hand_labels in enumerate(grid_labels(), start=1):
            for column, hand in enumerate(hand_labels, start=1):
                button = QPushButton(hand)
                button.setCheckable(True)
                button.setChecked(hand in self._selected)
                button.setFixedSize(42, 28)
                button.toggled.connect(lambda checked, value=hand: self._set_selected(value, checked))
                self._buttons[hand] = button
                grid.addWidget(button, row, column)
        layout.addLayout(grid)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)

    def _set_selected(self, hand: str, selected: bool) -> None:
        if selected:
            self._selected.add(hand)
        else:
            self._selected.discard(hand)

    def _select_matching(self, predicate) -> None:
        self._selected = {hand for hand in self._buttons if predicate(hand)}
        for hand, button in self._buttons.items():
            button.setChecked(hand in self._selected)

    def _invert(self) -> None:
        self._select_matching(lambda hand: hand not in self._selected)

    def selected_hands(self) -> set[str]:
        return set(self._selected)


#: The mark a favorite hand keeps in the Flags cell while the Annotations column
#: is hidden (#973, #976): the same star, from the one module that draws it, so
#: the two never drift apart.
FAVORITE_FLAG = FAVORITE_MARK


class GuiHandViewer(QSplitter):
    def __init__(self, config, querylist, mainwin) -> None:
        QSplitter.__init__(self, mainwin)
        self.config = config
        self.main_window = mainwin
        self.sql = querylist
        self.replayer: Any = None
        # The hero of each hand, by hand id, when another tab sent them (#827).
        self.sent_heroes: dict[Any, str] = {}

        self.db = Database.Database(self.config, sql=self.sql)
        # Tag, note, review and favorite actions, shared with the tournament viewer (#976).
        self.annotations = AnnotationActions(self)

        filters_display = {
            "Presets": True,
            "Heroes": True,
            "Sites": True,
            "Games": True,
            "Currencies": False,
            "Limits": True,
            "LimitSep": True,
            "LimitType": True,
            "Positions": True,
            "Type": True,
            "UseType": "ring",
            "Seats": False,
            "SeatSep": False,
            "Dates": True,
            "Cards": False,
            "Groups": False,
            "GroupsAll": False,
            "Button1": True,
            "Button2": False,
        }

        self.filters = Filters.Filters(self.db, display=filters_display)
        self.filters.registerButton1Name("Load Hands")
        self.filters.registerButton1Callback(self.loadHands)
        self.filters.registerCardsCallback(self.filter_cards_cb)

        self._starting_hands: set[str] = set()
        self.filterPanel = QWidget()
        self.filterPanelLayout = QVBoxLayout(self.filterPanel)
        self.filterPanelLayout.setContentsMargins(0, 0, 0, 0)
        self.filterPanelLayout.addWidget(self.filters)
        self.advancedFilters = self._build_advanced_filters()
        self.filterPanelLayout.addWidget(self.advancedFilters)
        self.filterPanelLayout.addStretch(1)

        # Apply stays in view under the scrolling filter panel (#951).
        scroll = self.filters.build_sidebar(self.filterPanel)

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
            self.config, **deck_preferences.deck_kwargs(self.config, deck_preferences.HAND_VIEWER, 30, 42)
        )
        self.cardImages = self.init_card_images()
        # Configure → Cards and table redraws this list and its preview in place (#1820).
        appearance_bus.subscribe(self.appearance_changed)

        # !Dict of colnames and their column idx in the model/ListStore
        self.colnum = {
            "Date": 0,
            "Flags": 1,
            "Annotations": 2,
            "Stakes": 3,
            "Players": 4,
            "Pos": 5,
            "Street0": 6,
            "Action0": 7,
            "Street1-4": 8,
            "Action1-4": 9,
            "Combo": 10,
            "Won": 11,
            "Bet": 12,
            "Net": 13,
            "Game": 14,
            "HandId": 15,
            "Total Pot": 16,
            "Rake": 17,
            "SiteHandNo": 18,
            "Splash": 19,
        }
        self.column_keys = list(self.colnum)
        self.view = QTableView()
        self.view.setItemDelegate(HandViewerSelectionDelegate(self.view))
        self.view.setSelectionBehavior(QTableView.SelectRows)
        self.model = QStandardItemModel(0, len(self.colnum), self.view)
        self.filterModel = QSortFilterProxyModel()
        self.filterModel.setSourceModel(self.model)
        self.filterModel.setSortRole(Qt.ItemDataRole.UserRole)

        self.view.setModel(self.filterModel)
        apply_hand_viewer_selection_style(self.view)
        self.view.verticalHeader().hide()
        header = self.view.horizontalHeader()
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_column_menu)
        self.model.setHorizontalHeaderLabels(
            [
                _("Date"),
                _("Flags"),
                _("Annotations"),
                _("Stakes"),
                _("Nb Players"),
                _("Position"),
                _("Hands"),
                _("Preflop Action"),
                _("Board"),
                _("Postflop Action"),
                _("Made hand"),
                _("Won"),
                _("Bet"),
                _("Net"),
                _("Game"),
                _("HandId"),
                _("Total Pot"),
                _("Rake"),
                _("SiteHandId"),
                _("Splash"),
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

        # Pagination state: the full list of hand ids is kept and only one page
        # is reconstructed/rendered at a time (each hand is rebuilt from the DB,
        # which is expensive on large databases such as GGPoker).
        self.all_handids: list[Any] = []
        self.page = 0
        get_preferences = getattr(self.config, "get_hand_viewer_preferences", None)
        preferences = get_preferences() if callable(get_preferences) else None
        page_size, saved_columns = (
            preferences if isinstance(preferences, tuple) and len(preferences) == 2 else (100, None)
        )
        self.page_size: int = page_size
        self.visible_columns = (
            set(self.column_keys) if saved_columns is None else saved_columns.intersection(self.column_keys)
        )
        # The rebuilt hands, bounded to a few pages (see hand_viewer_paging; #857,
        # after thecrawler1's fork, like the hand-number search below).
        self.hands: HandCache = HandCache()
        # Each loaded hand id's place in all_handids, built on the first search.
        self._positions: dict[Any, int] | None = None
        # True while a page is being rebuilt, so a click on Prev/Next or a
        # search during its processEvents() cannot start another one.
        self._loading = False
        self._stale = False
        # The annotations of the page on screen and the column that shows them, shared
        # with the tournament viewer rather than cloned (#976).
        self.annotation_column = AnnotationsColumn(
            self.model,
            self.colnum,
            lambda: getattr(self, "db", None),
            star_in_flags=lambda: "Annotations" not in getattr(self, "visible_columns", set()),
            colors=lambda: self._cell_colors,
        )
        # The hands a tag control opened from the context menu acts on; None means
        # the rows selected in the table.
        self._pending_tag_hands: list[int] | None = None
        # A tag set while the list is open can change who matches the filters; the hands
        # are read again once the list closes, because a reload takes the list with it.
        self._population_due = False
        self._has_loaded_hand_query = False
        self._last_hand_query_ok = True
        self._external_hand_selection = False
        # The theme's result colours, read once per page: a change redraws the annotations.
        self._cell_colors: dict[str, QColor] | None = None
        # The column every loaded hand is sorted on, and its direction (#941), and
        # the database values that sort reads, for the hands they were read for.
        self._sort_column: str | None = None
        self._sort_descending = False
        self._sort_keys: dict[int, SortKeys] | None = None
        self._sort_keys_ids: frozenset[Any] = frozenset()

        self.pagerBox = QHBoxLayout()
        self.pagerBox.setSpacing(2)
        # This row sits inside a resizable scroll-area child; the default 9 px
        # layout margins extend it 8 px past its parent at the 1400 px audit size.
        self.pagerBox.setContentsMargins(0, 0, 0, 0)
        self.prevPageButton = QPushButton(_("◀ Prev"))
        self.nextPageButton = QPushButton(_("Next ▶"))
        self.pageLabel = QLabel("")
        self.page_size_combo = QComboBox()
        for size in HAND_VIEWER_PAGE_SIZES:
            self.page_size_combo.addItem(str(size), size)
        self.page_size_combo.setCurrentIndex(self.page_size_combo.findData(self.page_size))
        self.page_size_combo.setToolTip(_("Hands shown per page"))
        self.page_size_combo.currentIndexChanged.connect(self._page_size_changed)
        self.prevPageButton.clicked.connect(self.prev_page)
        self.nextPageButton.clicked.connect(self.next_page)
        self.pagerBox.addWidget(self.prevPageButton)
        self.pagerBox.addWidget(self.nextPageButton)
        self.pagerBox.addWidget(self.pageLabel)
        self.pagerBox.addWidget(QLabel(_("Per page:")))
        self.pagerBox.addWidget(self.page_size_combo)
        self.hand_search = QLineEdit()
        self.hand_search.setPlaceholderText(_("Find hand #"))
        self.hand_search.setToolTip(
            _("Room hand number (as in the hand history) or fpdb hand id; searches every loaded page")
        )
        self.hand_search.setClearButtonEnabled(True)
        self.hand_search.setMaximumWidth(220)
        self.hand_search.returnPressed.connect(lambda: self.find_hand(self.hand_search.text()))
        self.pagerBox.addWidget(self.hand_search)
        self.hand_search_status = QLabel("")
        self.pagerBox.addWidget(self.hand_search_status)
        self.pagerBox.addStretch(1)
        # Flag filters (applied at the SQL level on the next Load Hands).
        self.flagAllIn = QCheckBox("AI")
        self.flagShowdown = QCheckBox("SD")
        self.flagRunItTwice = QCheckBox("RIT")
        self.flagCashout = QCheckBox("CO$")
        self.flagBombPot = QCheckBox("Bomb")
        self.flagDoubleBoard = QCheckBox("2xB")
        _flag_tips = {
            "AI": "went all-in",
            "SD": "saw showdown",
            "RIT": "run it twice/three",
            "CO$": "EV cashout",
            "Bomb": "bomb pot",
            "2xB": "double board",
        }
        for cb in (
            self.flagAllIn,
            self.flagShowdown,
            self.flagRunItTwice,
            self.flagCashout,
            self.flagBombPot,
            self.flagDoubleBoard,
        ):
            # Keep each label at its style's full check-box width. The scroll row
            # carries excess controls; shrinking adjacent boxes overlaps their text.
            cb.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            cb.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect, True)
            cb.setToolTip(_("Filter: ") + _flag_tips[cb.text()])
            cb.stateChanged.connect(lambda _state: self.loadHands(None))
            self.pagerBox.addWidget(cb)
        self.flagSplashPot = QComboBox()
        self.flagSplashPot.addItem(_("All hands"), "all")
        self.flagSplashPot.addItem(_("Splash pots only"), "only")
        self.flagSplashPot.addItem(_("Exclude splash pots"), "exclude")
        self.flagSplashPot.setToolTip(_("Filter: splash pot"))
        self.flagSplashPot.currentIndexChanged.connect(lambda _index: self.loadHands(None))
        self.pagerBox.addWidget(self.flagSplashPot)
        self._build_favorite_filters()
        self._build_row_tag_control()
        pager = self._pager_row()
        self.handsVBox.addWidget(pager)
        self._update_pager()

        self._apply_visible_columns()
        # Dragged and resized columns survive a reload and a restart; Ctrl+C copies (#944).
        self._columns = ColumnLayout(
            self.view,
            "hand_viewer",
            self.config,
            key_for=self._column_key,
            default_order=DEFAULT_COLUMN_ORDER,
        )
        self._columns.restore()
        self._fit_columns()
        install_copy_shortcut(self.view)
        # A header click sorts every loaded hand, not the page on screen (#941):
        # Qt's own sorting only reaches the rows of the current page.
        self.view.setSortingEnabled(False)
        header = self.view.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        header.sectionClicked.connect(self._header_clicked)
        selection = self.view.selectionModel()
        if selection is not None:
            selection.selectionChanged.connect(self._selection_changed)
        self._selection_changed()
        from fpdb_3_legacy.hand_preview import HandListPane

        self.hand_list_pane = HandListPane(self)
        self.report_layout.set_results(self.hand_list_pane)
        self.handsVBox.removeWidget(pager)
        self.handsVBox.addWidget(pager)

    def _pager_row(self) -> QScrollArea:
        """The quick filters, in a row that scrolls sideways when it cannot fit (#976).

        The top row holds the review filter and the tag pickers, the bottom one the
        paging, the search and the flag filters; on its own either asks for more width
        than a small window offers, and shaving a control below the width it needs to
        say its value is the defect #976 fixed. Each row therefore keeps every control
        at its own width and the view scrolls sideways, instead of squeezing them.
        """
        row = QWidget()
        row.setObjectName("handViewerPagerRow")
        row.setLayout(self.pagerBox)
        # Minimum, never a squeeze: below the width its controls need, the row keeps
        # them whole and the scroll area moves, rather than shaving a control so that
        # its own text no longer fits inside it (#976).
        row.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        rows = QWidget()
        rows.setObjectName("handViewerQuickRows")
        stack = QVBoxLayout()
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(0)
        stack.addWidget(self._annotation_row())  # the filter this release adds, first
        stack.addWidget(row)
        rows.setLayout(stack)
        scroll = QScrollArea()
        scroll.setObjectName("handViewerPager")
        scroll.setWidget(rows)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        # Both rows, and the scrollbar they may need: a fixed height that forgot the
        # bar would clip the bottom row of a window too narrow for it.
        scroll.setFixedHeight(rows.sizeHint().height() + scroll.horizontalScrollBar().sizeHint().height())
        self.pager_scroll = scroll
        return scroll

    def _column_key(self, logical: int) -> str | None:
        return self.column_keys[logical] if logical < len(self.column_keys) else None

    def _fit_columns(self) -> None:
        """Fit the columns to the page, keeping the widths the user set (#944)."""
        columns = getattr(self, "_columns", None)
        if columns is not None:
            columns.fit()
        else:
            self.view.resizeColumnsToContents()

    def _apply_visible_columns(self) -> None:
        for name, index in self.colnum.items():
            self.view.setColumnHidden(index, name not in self.visible_columns)

    def _save_view_preferences(self) -> None:
        try:
            save_preferences = getattr(self.config, "set_hand_viewer_preferences", None)
            if callable(save_preferences):
                save_preferences(self.page_size, self.visible_columns)
        except Exception:  # noqa: BLE001 - unsaved preferences should not break hand review.
            log.exception("Could not save Hand Viewer preferences")

    def _show_column_menu(self, position) -> None:
        header = self.view.horizontalHeader()
        menu = QMenu(self)
        for name, index in self.colnum.items():
            action = menu.addAction(self.model.headerData(index, Qt.Orientation.Horizontal))
            action.setCheckable(True)
            action.setChecked(name in self.visible_columns)
            action.toggled.connect(lambda shown, key=name: self._set_column_visible(key, shown))
        menu.addSeparator()
        self._columns.add_header_actions(menu)
        menu.exec(header.viewport().mapToGlobal(position))

    def _set_column_visible(self, name: str, visible: bool) -> None:
        if visible:
            self.visible_columns.add(name)
        else:
            self.visible_columns.discard(name)
        self._apply_visible_columns()
        if visible:
            columns = getattr(self, "_columns", None)
            if columns is not None:
                columns.fit_column(self.colnum[name])
            else:
                self.view.resizeColumnToContents(self.colnum[name])
        if name == "Annotations":
            # The star lives in the column that is on screen, and never in both (#976);
            # the cells are repainted too, so the column shows the current state when
            # it comes back rather than what it held when it went away.
            self._refresh_annotation_cells()
        self._save_view_preferences()

    def _header_clicked(self, index: int) -> None:
        """Sort on the clicked column: ascending first, then the other way on each click."""
        name = next((key for key, column in self.colnum.items() if column == index), None)
        if name is None:
            return
        descending = getattr(self, "_sort_column", None) == name and not getattr(self, "_sort_descending", False)
        if name in SORTABLE:
            self.sort_hands(name, descending)
            return
        # Flags, actions, board, made hand and game have no stored value to sort
        # every hand on: these still order the page shown, and say so.
        self._sort_column, self._sort_descending = name, descending
        order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
        role = Qt.ItemDataRole.UserRole if name == "Game" else Qt.ItemDataRole.DisplayRole
        self.filterModel.setSortRole(role)
        self.filterModel.sort(index, order)
        self.filterModel.setSortRole(Qt.ItemDataRole.UserRole)
        self.view.horizontalHeader().setSortIndicator(index, order)
        self._set_search_status(_("This column sorts the current page only"))

    def sort_hands(self, column: str, descending: bool = False) -> bool:
        """Order every loaded hand by ``column`` and show the page of the selected hand.

        The selected hand stays selected when it is among the loaded hands. Returns
        False, with the page shown before left as it was, if the values could not be
        read or the rebuild was aborted.
        """
        with interactive_work("hand-viewer-sort"):
            if not self.all_handids:
                return False
            keys = self._sort_keys_for(self.all_handids)
            if keys is None:
                self._set_search_status(_("Sorting failed"))
                return False
            selected = self._selected_hand_id()
            ordered = sorted_hand_ids(self.all_handids, keys, column, descending)
            page = ordered.index(selected) // self.page_size if selected in ordered else 0
            # The rows arrive in the new order: no sort of the page on top of it.
            self.filterModel.sort(-1)
            if not self._show_page(ordered, page, self.hands):
                return False
            self._sort_column, self._sort_descending = column, descending
            order = Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
            self.view.horizontalHeader().setSortIndicator(self.colnum[column], order)
            if selected is not None:
                self._select_hand_row(selected)
            self._set_search_status("")
            return True

    def _apply_sort(self, hand_ids: list[Any]) -> list[Any]:
        """Newly loaded ``hand_ids`` in the order of the column sorted on, if any."""
        column: str | None = getattr(self, "_sort_column", None)
        descending = bool(getattr(self, "_sort_descending", False))
        proxy = getattr(self, "filterModel", None)
        if proxy is not None:
            proxy.sort(-1)  # the rows arrive in the order wanted
        if column is None or column not in SORTABLE:
            # A page-only sort does not carry over to other hands.
            self._sort_column, self._sort_descending = None, False
            view = getattr(self, "view", None)
            if view is not None:
                view.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
            return hand_ids
        keys = self._sort_keys_for(hand_ids)
        if keys is None:
            return hand_ids
        return sorted_hand_ids(hand_ids, keys, column, descending)

    def _sort_keys_for(self, hand_ids: list[Any]) -> dict[int, SortKeys] | None:
        """The sort values of ``hand_ids``, read once per set of loaded hands."""
        wanted = frozenset(hand_ids)
        if self._sort_keys is not None and self._sort_keys_ids == wanted:
            return self._sort_keys
        sql = self.db.sql.query
        try:
            rows = fetch_sort_rows(
                self.db.get_cursor(), sql["handViewerSortRows"], sql.get("placeholder", "%s"), list(hand_ids)
            )
        except Exception:  # noqa: BLE001 - a failed read must not break the viewer.
            log.warning("Hand Viewer: could not read the values to sort on", exc_info=True)
            return None
        finally:
            # Leave no read transaction open on the tab's connection.
            with contextlib.suppress(Exception):
                self.db.rollback()
        # The same hero rule as the rows: the values sorted are the values shown.
        keys = build_sort_keys(
            rows,
            lambda hand_id, hand: self._sent_hero(hand_id, hand) or self.filters.get_hero_for_site(hand.sitename, hand),
        )
        self._sort_keys, self._sort_keys_ids = keys, wanted
        return keys

    def _selected_hand_id(self) -> int | None:
        index = self.view.currentIndex()
        if not index.isValid():
            return None
        try:
            return int(index.sibling(index.row(), self.colnum["HandId"]).data())
        except (TypeError, ValueError):
            return None

    def displayed_hand_ids(self) -> list[Any]:
        """Every loaded hand id in the order the table shows them.

        The current page follows the rows on screen (it may have been sorted on a
        column that only orders the page); the other pages follow the loaded list.
        """
        ids = list(dict.fromkeys(self.all_handids))
        proxy = getattr(self, "filterModel", None)
        if proxy is None:
            return ids
        page_size = getattr(self, "page_size", len(ids)) or len(ids)
        start = getattr(self, "page", 0) * page_size
        page_ids = ids[start : start + page_size]
        column = self.colnum["HandId"]
        shown: list[Any] = []
        for row in range(proxy.rowCount()):
            with contextlib.suppress(TypeError, ValueError):
                shown.append(int(proxy.index(row, column).data()))
        on_page = set(page_ids)
        shown = [hand_id for hand_id in dict.fromkeys(shown) if hand_id in on_page]
        seen = set(shown)
        rest = [hand_id for hand_id in page_ids if hand_id not in seen]
        return ids[:start] + shown + rest + ids[start + page_size :]

    def _page_size_changed(self, _index: int) -> None:
        size = self.page_size_combo.currentData()
        if size is None or size == self.page_size:
            return
        old_size, old_page = self.page_size, self.page
        first_hand = old_page * old_size
        new_page = first_hand // size
        self.page_size = size
        if self.all_handids and not self._show_page(self.all_handids, new_page, HandCache(self.hands)):
            self.page_size = old_size
            self.page_size_combo.setCurrentIndex(self.page_size_combo.findData(old_size))
            self._update_pager()
            return
        self._save_view_preferences()

    def mark_stale(self) -> None:
        """Mark this result set out of date after stored hands have changed."""
        if not self._has_loaded_hand_query:
            return
        self._stale = True
        self._set_search_status(_("New hands are available; refresh pending"))

    def refresh_if_stale(self) -> bool:
        """Refresh an invalidated result set, keeping the displayed page on abort."""
        if not getattr(self, "_stale", False) or getattr(self, "_loading", False):
            return False
        selected_rows = self.view.selectionModel().selectedRows()
        selected = None
        if selected_rows:
            selected = selected_rows[0].siblingAtColumn(self.colnum["HandId"]).data()
        uses_own_filters = not getattr(self, "_external_hand_selection", False)
        request = self.filters.mark_applied() if uses_own_filters else None
        try:
            if uses_own_filters:
                try:
                    hand_ids = self.get_hand_ids_from_date_range(
                        self.filters.getDates()[0],
                        self.filters.getDates()[1],
                    )
                except Exception:  # noqa: BLE001 - retain old rows and retry on next activation.
                    log.exception("Hand Viewer refresh failed")
                    self._set_search_status(_("Refresh failed; activate this tab to retry"))
                    return False
                if not getattr(self, "_last_hand_query_ok", True):
                    self._set_search_status(_("Refresh could not be completed; activate this tab to retry"))
                    return False
            else:
                # Keep the explicit subset supplied by Results Calendar; its
                # selection cannot be reconstructed from this tab's own filters.
                hand_ids = list(self.all_handids)
            # Imported hands change what is sorted on: read the values again, and
            # keep the column sorted on, before working out the selected hand's page.
            self._sort_keys = None
            hand_ids = self._apply_sort(hand_ids)
            page = min(self.page, max(0, (len(hand_ids) - 1) // self.page_size))
            if selected is not None:
                with contextlib.suppress(ValueError):
                    page = hand_ids.index(int(selected)) // self.page_size
            self._set_search_status(_("Refreshing hands…"))
            loaded = self.reload_hands([]) if not hand_ids else self._show_page(hand_ids, page, HandCache())
            if not loaded:
                self._set_search_status(_("Refresh cancelled; activate this tab to retry"))
                if request is not None:
                    self.filters.mark_cancelled(request)  # the page on screen stays what it is
                return False
            self._stale = False
            self._set_search_status("")
            if request is not None:
                self.filters.mark_displayed(request)  # this reload is the sidebar's population
            if selected is not None:
                self._select_hand_row(selected)
            return True
        finally:
            filters = getattr(self, "filters", None)
            end_read_transaction = getattr(filters, "end_read_transaction", None)
            if callable(end_read_transaction):
                end_read_transaction()

    def _build_advanced_filters(self) -> QGroupBox:
        group = ResponsiveFormGroup(_("Advanced review filters"))
        # A form can move a field below its label when the sidebar is narrow.
        # Its size hints follow the current font, style and translated labels.
        form = group.form
        self.startingHandButton = WrappingButton(_("Choose hands…"))  # pylint: disable=invalid-name  # legacy public API
        self.startingHandSummary = QLabel(_("All starting hands"))
        self.startingHandButton.clicked.connect(self._choose_starting_hands)
        self.startingHandSummary.setWordWrap(True)
        starting = QWidget()
        starting_layout = QVBoxLayout(starting)
        starting_layout.setContentsMargins(0, 0, 0, 0)
        starting_layout.addWidget(self.startingHandButton)
        starting_layout.addWidget(self.startingHandSummary)
        form.addRow(_("Hold'em starting hand"), starting)

        self.exactCard1 = QComboBox()
        self.exactCard2 = QComboBox()
        cards = [f"{rank}{suit}" for rank in "AKQJT98765432" for suit in "shdc"]
        for selector in (self.exactCard1, self.exactCard2):
            selector.addItem(_("Any card"), None)
            for card in cards:
                selector.addItem(card, card)
        exact = ResponsiveButtons()
        exact.add_button(self.exactCard1, 1)
        exact.add_button(self.exactCard2, 1)
        form.addRow(_("Exact known cards"), exact)

        self.preflopFilter = QComboBox()
        for label, value in (
            (_("Any"), ""),
            (_("VPIP"), "vpip"),
            (_("Did not VPIP"), "not_vpip"),
            (_("RFI"), "rfi"),
            (_("Limp"), "limp"),
            (_("Call open"), "call_open"),
            (_("3-bet"), "three_bet"),
            (_("4-bet"), "four_bet"),
            (_("Squeeze"), "squeeze"),
            (_("Faced open"), "faced_open"),
            (_("Faced 3-bet"), "faced_three_bet"),
            (_("Went all-in"), "all_in"),
        ):
            self.preflopFilter.addItem(label, value)
        form.addRow(_("Preflop"), self.preflopFilter)

        self.postflopFilter = QComboBox()
        for label, value in (
            (_("Any"), ""),
            (_("Saw flop"), "saw_flop"),
            (_("Saw turn"), "saw_turn"),
            (_("Saw river"), "saw_river"),
            (_("Bet"), "bet"),
            (_("Called"), "call"),
            (_("Raised"), "raise"),
            (_("Checked"), "check"),
            (_("Folded"), "fold"),
            (_("Continuation bet"), "cbet"),
            (_("Faced c-bet"), "faced_cbet"),
            (_("Check-raise"), "check_raise"),
            (_("Showdown"), "showdown"),
        ):
            self.postflopFilter.addItem(label, value)
        form.addRow(_("Postflop"), self.postflopFilter)

        self.potMinBB = QLineEdit()
        self.potMinBB.setPlaceholderText(_("min BB"))
        self.potMaxBB = QLineEdit()
        self.potMaxBB.setPlaceholderText(_("max BB"))
        self.netMinBB = QLineEdit()
        self.netMinBB.setPlaceholderText(_("min BB"))
        self.netMaxBB = QLineEdit()
        self.netMaxBB.setPlaceholderText(_("max BB"))
        self.stackMinBB = QLineEdit()
        self.stackMinBB.setPlaceholderText(_("min BB"))
        self.stackMaxBB = QLineEdit()
        self.stackMaxBB.setPlaceholderText(_("max BB"))
        self.playersMin = QLineEdit()
        self.playersMin.setPlaceholderText(_("min"))
        self.playersMax = QLineEdit()
        self.playersMax.setPlaceholderText(_("max"))
        for widget in (
            self.potMinBB,
            self.potMaxBB,
            self.netMinBB,
            self.netMaxBB,
            self.stackMinBB,
            self.stackMaxBB,
        ):
            widget.setValidator(QDoubleValidator(-1_000_000, 1_000_000, 4, widget))
        for widget in (self.playersMin, self.playersMax):
            widget.setValidator(QIntValidator(0, 100, widget))
        for label, low, high in (
            (_("Final pot (BB)"), self.potMinBB, self.potMaxBB),
            (_("Net result (BB)"), self.netMinBB, self.netMaxBB),
            (_("Effective stack (BB)"), self.stackMinBB, self.stackMaxBB),
            (_("Players in hand"), self.playersMin, self.playersMax),
        ):
            bounds = ResponsiveButtons()
            bounds.add_button(low, 1)
            bounds.add_button(high, 1)
            form.addRow(label, bounds)

        self.sizingBucketFilter = QComboBox()
        self.sizingBucketFilter.addItem(_("Any sizing"), "")
        for label, value in (
            (_("Under 25% pot"), "under_25"),
            (_("25–50% pot"), "25_50"),
            (_("50–75% pot"), "50_75"),
            (_("75–100% pot"), "75_100"),
            (_("100–150% pot"), "100_150"),
            (_("Over 150% pot"), "over_150"),
        ):
            self.sizingBucketFilter.addItem(label, value)
        form.addRow(_("Bet / raise sizing"), self.sizingBucketFilter)
        # Keep each selector's minimum hint independent of its longest option.
        for selector in (self.exactCard1, self.exactCard2, self.preflopFilter, self.postflopFilter, self.sizingBucketFilter):
            selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            selector.setMinimumContentsLength(8)
            # The full choice remains available when a translation exceeds the field.
            selector.setToolTip(selector.currentText())
            selector.currentTextChanged.connect(selector.setToolTip)
            popup_width = max(selector.fontMetrics().horizontalAdvance(selector.itemText(i))
                              for i in range(selector.count())) + 32
            selector.view().setMinimumWidth(popup_width)

        self.applyAdvancedFilters = WrappingButton(_("Apply review filters"))  # pylint: disable=invalid-name  # legacy public API
        self.applyAdvancedFilters.clicked.connect(lambda: self.loadHands(None))
        form.addRow(self.applyAdvancedFilters)
        for row in range(form.rowCount()):
            item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            label_widget = item.widget() if item is not None else None
            if isinstance(label_widget, QLabel):
                label_widget.setWordWrap(True)
        return group

    def _choose_starting_hands(self) -> None:
        dialog = StartingHandPickerDialog(self._starting_hands, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._starting_hands = dialog.selected_hands()
            count = len(self._starting_hands)
            self.startingHandSummary.setText(
                _("All starting hands") if not count else _("{} classes selected").format(count)
            )

    @staticmethod
    def _optional_number(widget, cast):
        text = widget.text().strip()
        if not text:
            return None
        if cast is float:
            text = text.replace(",", ".")
        return cast(text)

    def _advanced_filter_values(self) -> dict[str, Any]:
        values = {
            "starting_hands": sorted(self._starting_hands),
            "exact_card_1": self.exactCard1.currentData(),
            "exact_card_2": self.exactCard2.currentData(),
            "preflop": self.preflopFilter.currentData(),
            "postflop": self.postflopFilter.currentData(),
            "pot_min_bb": self._optional_number(self.potMinBB, float),
            "pot_max_bb": self._optional_number(self.potMaxBB, float),
            "net_min_bb": self._optional_number(self.netMinBB, float),
            "net_max_bb": self._optional_number(self.netMaxBB, float),
            "stack_min_bb": self._optional_number(self.stackMinBB, float),
            "stack_max_bb": self._optional_number(self.stackMaxBB, float),
            "sizing_bucket": self.sizingBucketFilter.currentData(),
            "players_min": self._optional_number(self.playersMin, int),
            "players_max": self._optional_number(self.playersMax, int),
        }
        for minimum, maximum, label in (
            ("pot_min_bb", "pot_max_bb", "final pot"),
            ("net_min_bb", "net_max_bb", "net result"),
            ("stack_min_bb", "stack_max_bb", "effective stack"),
            ("players_min", "players_max", "players in hand"),
        ):
            low, high = values[minimum], values[maximum]
            if low is not None and high is not None and low > high:
                raise ValueError(_("The minimum cannot exceed the maximum for {}.").format(label))
        return values

    def _analytics_filter_warning(self, filters: dict[str, Any]) -> str:
        """Explain when selected filters depend on analytics rows that are not readable."""
        required = required_analytics_subsystems(filters)
        if not required:
            return ""
        try:
            from fpdb_3_legacy.analytics_lifecycle import subsystem_statuses

            statuses = subsystem_statuses(self.db)
        except Exception:  # noqa: BLE001 - do not silently return a misleading empty result
            log.warning("Could not verify analytics status for Hand Viewer filters", exc_info=True)
            return _(
                "The analytics status needed by these filters could not be verified. "
                "No results were queried; check the database and rebuild analytics data before retrying.",
            )

        stale = [statuses[name] for name in required if statuses[name].is_stale]
        if not stale:
            return ""
        older = [status.name for status in stale if status.recorded_version < status.code_version]
        newer = [status.name for status in stale if status.recorded_version > status.code_version]
        messages = []
        if older:
            messages.append(
                _("These filters need missing or outdated analytics data: {names}.").format(
                    names=", ".join(older),
                )
            )
            messages.append(_("Use Database → Rebuild Analytics Data, then retry the filter."))
        if newer:
            messages.append(
                _("These analytics rows were created by a newer fpdb version: {names}.").format(
                    names=", ".join(newer),
                )
            )
            messages.append(_("Upgrade fpdb before using these filters."))
        messages.append(_("No hands were queried, to avoid presenting an incomplete result as empty."))
        return "\n\n".join(messages)

    def close_owned_database(self) -> None:
        """Release the connection created for this tab."""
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
        request = self.filters.mark_applied()  # one request for this load, dates included (#1087)
        with interactive_work("hand-viewer-load"):
            hand_ids = self.get_hand_ids_from_date_range(
                self.filters.getDates()[0],
                self.filters.getDates()[1],
            )
            if not getattr(self, "_last_hand_query_ok", True):
                # No query ran: the hands on screen, and the chips that describe them, stand.
                self.filters.mark_failed(request)
                return
            if self.reload_hands(hand_ids):
                # Only a load that went through describes what is shown: an aborted one
                # leaves the previous hands, and the chips that go with them.
                self.filters.mark_displayed(request)
                self._has_loaded_hand_query = True
                self._stale = False
                self._set_search_status("")
            else:
                self.filters.mark_cancelled(request)

    def get_hand_ids_from_date_range(self, start, end):
        self._last_hand_query_ok = False
        q = self.db.sql.query["handsInRangeSessionFilter"]
        q = q.replace("<datetest>", "between '" + start + "' and '" + end + "'")

        # Apply filters
        q = self.filters.replace_placeholders_with_filter_values(q)

        # Flag filters (AI / SD / RIT) appended as extra WHERE conditions.
        extra = [
            condition
            for flag, condition in QUICK_FLAG_CONDITIONS
            if getattr(self, flag, None) and getattr(self, flag).isChecked()
        ]
        splash_condition = self._splash_filter_condition()
        if splash_condition:
            extra.append(splash_condition)
        placeholder = getattr(self.db.sql, "query", {}).get("placeholder", "%s")
        try:
            advanced_values = self._advanced_filter_values() if hasattr(self, "_advanced_filter_values") else {}
        except ValueError as exc:
            QMessageBox.warning(self, _("Invalid review filter"), str(exc))
            return []
        analytics_warning = self._analytics_filter_warning(advanced_values)
        if analytics_warning:
            QMessageBox.warning(self, _("Analytics data unavailable"), analytics_warning)
            return []
        advanced, advanced_params = build_filter_clauses(advanced_values, placeholder)
        extra.extend(advanced)
        favorite_values = self._favorite_filter_values() if hasattr(self, "_favorite_filter_values") else {}
        favorite, favorite_params = build_bookmark_clauses(favorite_values, placeholder)
        extra.extend(favorite)
        advanced_params = (*advanced_params, *favorite_params)
        if extra:
            q = q + " AND " + " AND ".join(extra)
        q = escape_literal_percent(q, placeholder)

        # Diagnostic: log the fully-assembled query and the active filter state so
        # missing-hands issues (e.g. a category excluded by date/game/limit/position)
        # can be traced. Enable DEBUG logging for "gui_hand_viewer" to see it.
        log.debug("Load Hands SQL:\n%s", q)
        log.debug(
            "Load Hands filters | dates=%s..%s games=%s limits=%s positions=%s",
            start,
            end,
            sorted(self.filters.getGames()) if hasattr(self.filters, "getGames") else "?",
            self.filters.getLimits() if hasattr(self.filters, "getLimits") else "?",
            self.filters.getPositions() if hasattr(self.filters, "getPositions") else "?",
        )

        c = self.db.get_cursor()
        if advanced_params:
            c.execute(q, advanced_params)
        else:
            c.execute(q)
        result = [r[0] for r in c.fetchall()]
        self._last_hand_query_ok = True
        log.info("Load Hands matched %d hand(s) for dates %s..%s", len(result), start, end)
        return result

    def _splash_filter_condition(self) -> str | None:
        """Return the SQL condition for the selected splash-pot mode."""
        mode = "all"
        selector = getattr(self, "flagSplashPot", None)
        if selector is not None and hasattr(selector, "currentData"):
            mode = selector.currentData() or "all"
        return {
            "only": "h.splashPot > 0",
            "exclude": "(h.splashPot = 0 OR h.splashPot IS NULL)",
        }.get(mode)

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

    def reload_hands(
        self,
        handids,
        heroes: Mapping[Any, str] | None = None,
        *,
        external_hand_selection: bool = False,
    ) -> bool:
        """Show ``handids``; ``heroes`` names each hand's hero when another tab sends them.

        The Results calendar knows whose hands it sends, which this tab's own
        filters may not (a hero profile selected there, not here): without it,
        a hand with no hero by these filters was left out (#827). ``heroes`` is
        given hand by hand, never as a set of names, which on another site can
        be an opponent's. ``external_hand_selection`` marks subsets such as a
        session opened from the Session Viewer that must survive automatic
        refreshes independently of hero overrides.
        """
        if self._loading:
            return False
        self._set_search_status("")
        handids = list(handids)
        external_selection = external_hand_selection or heroes is not None
        if not handids:
            self.sent_heroes = dict(heroes or {})
            self._external_hand_selection = external_selection
            self.hands = HandCache()
            self.all_handids = []
            self._positions = None
            self.page = 0
            self.model.removeRows(0, self.model.rowCount())
            self._update_pager()
            gui_empty_state.show_no_data(self, context="Hand viewer", db=self.db)
            self._has_loaded_hand_query = True
            self._stale = False
            self._forget_applied_filters(external_selection)
            return True
        previous_heroes = self.sent_heroes
        previous_external_selection = getattr(self, "_external_hand_selection", False)
        # importhand reads it while the new hands are rebuilt.
        self.sent_heroes = dict(heroes or {})
        self._external_hand_selection = external_selection
        # New hands, or the same ones for another hero: the sort values are read again.
        self._sort_keys = None
        handids = self._apply_sort(handids)
        # The hero of a cached hand depends on the filters it was loaded with,
        # so the new hands go into a cache of their own. The table on screen
        # keeps its cache, and stays usable, until the new page replaces it;
        # aborting leaves both as they were.
        if not self._show_page(handids, 0, HandCache()):
            self.sent_heroes = previous_heroes
            self._external_hand_selection = previous_external_selection
            return False
        self._has_loaded_hand_query = True
        self._stale = False
        self._forget_applied_filters(external_selection)
        return True

    def _forget_applied_filters(self, external_selection: bool) -> None:
        """A selection sent from another tab is not the sidebar's population: drop its chips."""
        if external_selection:
            self.filters.clear_applied()

    def page_count(self) -> int:
        if not self.all_handids:
            return 1
        return (len(self.all_handids) + self.page_size - 1) // self.page_size

    def render_page(self, page: int | None = None) -> bool:
        """Rebuild and show page ``page`` of the loaded hands (the current one by default).

        Returns False, leaving the page shown before untouched, when aborted.
        """
        with interactive_work("hand-viewer-page"):
            return self._show_page(self.all_handids, self.page if page is None else page, self.hands)

    def _show_page(self, handids: list[Any], page: int, cache: HandCache) -> bool:
        """Rebuild page ``page`` of ``handids`` into ``cache``, then show it.

        The hands are rebuilt first and the table, the hand list and the cache
        are only replaced once they all are, so aborting leaves the page shown
        before, and the cache its rows read, untouched.
        """
        if self._loading:
            return False
        page_ids = handids[page * self.page_size : (page + 1) * self.page_size]
        hands = self._rebuild_hands(page_ids, cache)
        if hands is None:
            if cache is self.hands:
                shown = self.all_handids[self.page * self.page_size : (self.page + 1) * self.page_size]
                cache.trim(cache_limit(self.page_size), keep=shown)
            return False
        if handids is not self.all_handids:
            self._positions = None
        self.all_handids, self.hands, self.page = handids, cache, page
        cache.trim(cache_limit(self.page_size), keep=page_ids)
        self.model.removeRows(0, self.model.rowCount())
        self._cell_colors = self._result_colors()
        self._load_annotations(page_ids)
        for handid, hand in hands:
            try:
                self.addHandRow(handid, hand)
            except Exception as e:  # noqa: BLE001 - skip a bad hand, keep showing the rest.
                log.exception(f"Skipping hand {handid}: {e}")
        self._fit_columns()
        self._update_pager()
        return True

    def _rebuild_hands(self, page_ids: list[Any], cache: HandCache) -> list[tuple[Any, Any]] | None:
        """The hands of ``page_ids``, from ``cache`` or the database; None if aborted."""
        progress = QProgressDialog(_("Loading hands"), _("Abort"), 0, len(page_ids), self)
        progress.setValue(0)
        progress.show()
        self._loading = True
        hands: list[tuple[Any, Any]] = []
        try:
            for idx, handid in enumerate(page_ids):
                if progress.wasCanceled():
                    return None
                try:
                    if handid in cache:
                        cache.touch(handid)
                    else:
                        cache[handid] = self.importhand(handid)
                    hands.append((handid, cache[handid]))
                except Exception as e:  # noqa: BLE001 - skip a bad hand, keep loading the rest.
                    log.exception(f"Skipping hand {handid}: {e}")
                    cache.pop(handid, None)
                progress.setValue(idx + 1)
                if idx % 25 == 0:
                    QCoreApplication.processEvents()
            if progress.wasCanceled():
                return None
        finally:
            self._loading = False
            progress.close()
        return hands

    def _update_pager(self) -> None:
        total = len(self.all_handids)
        pages = self.page_count()
        self.pageLabel.setText(f"Page {self.page + 1}/{pages} · {total}")
        self.pageLabel.setMinimumWidth(self.pageLabel.sizeHint().width())
        self.prevPageButton.setEnabled(self.page > 0)
        self.nextPageButton.setEnabled(self.page < pages - 1)

    def prev_page(self) -> None:
        if self.page > 0:
            self.render_page(self.page - 1)

    def next_page(self) -> None:
        if self.page < self.page_count() - 1:
            self.render_page(self.page + 1)

    def _set_search_status(self, text: str) -> None:
        label = getattr(self, "hand_search_status", None)
        if label is not None:
            label.setText(text)

    def find_hand(self, text: str) -> bool:
        """Show and select the loaded hand whose number is ``text``, on whatever page it is.

        It looks the number up in the database, so pages never shown are
        searched too, and no hand is rebuilt but the page it is on.
        """
        with interactive_work("hand-viewer-search"):
            found = self._lookup_hand(text)
            if isinstance(found, str):
                self._set_search_status(found)
                return False
            hand_id, page = found
            if page != self.page and not self._show_page(self.all_handids, page, self.hands):
                self._set_search_status("")
                return False
            selected = self._select_hand_row(hand_id)
            if selected:
                self._set_search_status(_("Hand {} on page {}").format(hand_id, page + 1))
            else:
                self._set_search_status(_("Hand is on page {} but hidden (no hero or card filter)").format(page + 1))
            return selected

    def _lookup_hand(self, text: str) -> tuple[Any, int] | str:
        """The loaded hand numbered ``text`` and its page, or what to tell the user."""
        numbers = search_numbers(text)
        if not numbers:
            return _("Type a hand number") if text.strip() else ""
        if not self.all_handids:
            return _("Load hands first")
        try:
            matches = self._hands_matching(numbers)
        except Exception:  # noqa: BLE001 - a failed search must not break the viewer
            log.warning("Hand Viewer: hand search failed", exc_info=True)
            return _("Search failed")
        if self._positions is None:
            self._positions = hand_positions(self.all_handids)
        found = locate_hand(matches, numbers, self._positions, self.page_size)
        if found is not None:
            return found
        return _("Hand is not among the loaded hands (check the filters)") if matches else _("Hand not found")

    def _hands_matching(self, numbers: list[int]) -> list[tuple[Any, Any]]:
        """The ``(id, siteHandNo)`` of every stored hand numbered one of ``numbers``."""
        placeholder = self.db.sql.query.get("placeholder", "%s")
        query = self.db.sql.query["handsMatchingNumber"].replace("%s", placeholder)
        cursor = self.db.get_cursor()
        rows: list[tuple[Any, Any]] = []
        try:
            for number in numbers:
                cursor.execute(query, (number, number))
                rows.extend((row[0], row[1]) for row in cursor.fetchall())
        finally:
            # Leave no read transaction open on the tab's connection.
            with contextlib.suppress(Exception):
                self.db.rollback()
        return rows

    def _select_hand_row(self, hand_id: Any) -> bool:
        """Select and scroll to the row of ``hand_id`` on the page shown."""
        column = self.colnum["HandId"]
        wanted = str(hand_id)
        for row in range(self.filterModel.rowCount()):
            index = self.filterModel.index(row, column)
            if str(index.data()) == wanted:
                self.view.selectRow(row)
                self.view.scrollTo(index)
                return True
        return False

    @staticmethod
    def _result_colors() -> dict[str, QColor]:
        """Won/Net and Flags text colours that read on the hands table.

        The table follows the theme since #712, near-white under a light
        theme, where the former fixed yellow flags and pale grey zero results
        were nearly invisible.
        """
        colors = {"win": "#3fb56b", "lose": "#d66b6b", "neutral": "#c4cdd4", "flags": FLAGS_COLOR}
        try:
            from fpdb_3_legacy.ThemeManager import ThemeManager

            manager = ThemeManager()
            palette = manager.get_legacy_palette()
            background = palette["surface_panel"]
            colors = {
                "win": manager._readable_accent(palette["graph_up"], background),
                "lose": manager._readable_accent(palette["graph_down"], background),
                "neutral": palette["muted_text"],
                "flags": manager._readable_accent(FLAGS_COLOR, background),
            }
        except Exception:  # noqa: BLE001 - keep the default colours rather than fail a page
            log.debug("Unable to read theme colours for the hands table", exc_info=True)
        return {name: QColor(value) for name, value in colors.items()}

    def addHandRow(self, handid, hand) -> None:
        hero = hand.hero or self.filters.get_hero_for_site(hand.sitename, hand)
        if not hero:
            log.warning(f"Hero not found for site: {hand.sitename}")
            return

        won = hand.collectees.get(hero, 0)
        if not hasattr(hand, "net_collected") or not hand.net_collected:
            hand.calculate_net_collected()
        bet = 0
        if hero in hand.pot.committed:
            # Pot.removeMoney already removes uncalled bets from committed.
            bet = hand.pot.committed[hero]
        net = hand.net_collected.get(hero, 0)
        pos = hand.get_player_position(hero)
        nbplayers = len(hand.players)
        totalpot = hand.totalpot
        rake = hand.rake if hand.rake is not None else Decimal("0.00")
        sitehandid = hand.handid
        currency = str(hand.gametype.get("currency", "USD"))
        splash = getattr(hand, "splashPot", 0) or 0
        splash_won = (getattr(hand, "splashWinnings", {}) or {}).get(hero, 0) or 0
        base = hand.gametype["base"]
        category = hand.gametype.get("category", "")

        # Hero cards, board run(s) and per-street action depend on the game base.
        board_runs = []
        if base == "hold":
            holestr = hand.join_holecards(hero)
            single = (
                list(hand.board.get("FLOP", [])) + list(hand.board.get("TURN", [])) + list(hand.board.get("RIVER", []))
            )
            runs = []
            for run in (1, 2, 3):
                rc = (
                    list(hand.board.get(f"FLOP{run}", []))
                    + list(hand.board.get(f"TURN{run}", []))
                    + list(hand.board.get(f"RIVER{run}", []))
                )
                if rc:
                    runs.append(rc)
            board_runs = runs if runs else ([single] if single else [])
            # The street the first decision is taken on, which is not preflop
            # in every game: All-in or Fold deals the flop first and has no
            # preflop at all, so its whole first round belongs in this column.
            first_street = hand.actionStreets[1] if len(hand.actionStreets) > 1 else "PREFLOP"
            pre_actions = hand.get_actions_short(hero, first_street)
            later_streets = [s for s in ("FLOP", "TURN", "RIVER") if s != first_street]
            post_actions = "" if "F" in pre_actions else hand.get_actions_short_streets(hero, *later_streets)
        elif base == "stud":
            holestr = " ".join(hand.holecards["THIRD"][hero][0]) + " " + " ".join(hand.holecards["THIRD"][hero][1])
            later = []
            for s in ("FOURTH", "FIFTH", "SIXTH", "SEVENTH"):
                later.extend(hand.holecards[s][hero][0])
            if hero in getattr(hand, "sharedCard7Players", set()) and hand.sharedCard7:
                later.append(hand.sharedCard7)
            board_runs = [later] if later else []
            pre_actions = hand.get_actions_short(hero, "THIRD")
            post_actions = (
                ""
                if "F" in pre_actions
                else hand.get_actions_short_streets(hero, "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
            )
        else:  # draw
            holestr = hand.join_holecards(hero, street="DEAL")
            pre_actions = hand.get_actions_short(hero, "DEAL")
            post_actions = ""

        combo = (getattr(hand, "showdownStrings", {}) or {}).get(hero, "") or ""

        values = {
            "Date": self._format_datetime(hand),
            "Flags": self._flags_with_bookmark(handid, self._hand_flags(hand)),
            # Drawn, not written: the cell is built from the page's metadata after the
            # rows exist (see the Annotations branch below), never from a query here.
            "Annotations": "",
            "Stakes": hand.getStakesAsString(),
            "Players": str(nbplayers),
            "Pos": self._format_position(pos),
            "Street0": holestr,
            "Action0": pre_actions,
            "Street1-4": "",
            "Action1-4": post_actions,
            "Combo": combo,
            "Won": format_number(won),
            "Bet": format_number(bet),
            "Net": format_number(net),
            "Game": self._format_game(hand),
            "HandId": str(handid),
            "Total Pot": format_number(totalpot),
            "Rake": format_number(rake),
            "SiteHandNo": str(sitehandid),
            "Splash": self._format_splash(splash, splash_won, currency),
        }

        # The numbers themselves, never re-read from the text above: format_number
        # groups thousands ("1,234.50", "1 234,50"), which float() rejects, so a
        # result from 1,000 up lost its colour, currency and sort value (#941).
        amounts = {"Won": won, "Bet": bet, "Net": net, "Total Pot": totalpot, "Rake": rake}

        ordered = sorted(self.colnum.items(), key=lambda kv: kv[1])
        modelrow = [QStandardItem(str(values.get(name, ""))) for name, _idx in ordered]

        try:
            net_f = float(net)
        except (TypeError, ValueError):
            net_f = 0.0

        for name, idx in ordered:
            item = modelrow[idx]
            item.setEditable(False)
            if name == "Street0":
                item.setData(self.render_cards(holestr), Qt.ItemDataRole.DecorationRole)
                item.setData("", Qt.ItemDataRole.DisplayRole)
                item.setData(holestr, Qt.ItemDataRole.UserRole + 1)
                # Drawn as images over an empty text: copy the cards as text (#944).
                item.setData("".join(str(holestr or "").split()), EXPORT_ROLE)
            elif name == "Street1-4":
                flat = " ".join(c for run in board_runs for c in run)
                item.setData(self.render_boards(board_runs), Qt.ItemDataRole.DecorationRole)
                item.setData("", Qt.ItemDataRole.DisplayRole)
                item.setData(flat, Qt.ItemDataRole.UserRole + 1)
                # The runs themselves, so a redraw with another deck keeps them apart (#1820).
                item.setData([list(run) for run in board_runs], Qt.ItemDataRole.UserRole + 3)
                item.setData(" / ".join("".join(run) for run in board_runs), EXPORT_ROLE)
            elif name in amounts:
                try:
                    item.setData(float(amounts[name]), Qt.ItemDataRole.UserRole)
                except (TypeError, ValueError):
                    pass
                # Copied as the amount, not the formatted "1,234.50 $" (#944).
                item.setData(raw_number(amounts[name]), EXPORT_ROLE)
            elif name == "Splash":
                try:
                    item.setData(float(Decimal(str(splash)) / 100), Qt.ItemDataRole.UserRole)
                    item.setData(raw_number(Decimal(str(splash)) / 100), EXPORT_ROLE)
                except (TypeError, ValueError, ArithmeticError):
                    pass
            if name in ("Won", "Net"):
                try:
                    v = float(amounts[name])
                    currency = str(hand.gametype.get("currency", "USD"))
                    item.setData(format_currency(v, currency), Qt.ItemDataRole.DisplayRole)
                    if v:
                        set_tone(item, v)
                    else:
                        set_muted(item)
                except (TypeError, ValueError):
                    pass
            elif name == "Flags":
                item.setForeground(QBrush(QColor(FLAGS_COLOR)))  # made to read by the delegate
            elif name == "Annotations":
                # The page's annotations, read before these rows were built (#976).
                annotations_item = self._annotation_item(int(handid))
                item.setData(annotations_item.data(Qt.ItemDataRole.DecorationRole), Qt.ItemDataRole.DecorationRole)
                item.setData(annotations_item.data(EXPORT_ROLE), EXPORT_ROLE)
                item.setData(
                    annotations_item.data(Qt.ItemDataRole.AccessibleTextRole), Qt.ItemDataRole.AccessibleTextRole
                )
                item.setData("", Qt.ItemDataRole.DisplayRole)
            elif name == "Game":
                # Keep the raw category for the card filter / sorting.
                item.setData(category, Qt.ItemDataRole.UserRole)

        tip = self._hand_tooltip(hand, hero, won, net)
        # The Annotations cell names every tag the hand carries -- the folded ones
        # too -- and says whether it holds a note and where it is in the review; that
        # is what a screen reader announces, and it replaces the general tip (#976).
        annotation_tip = self.annotation_column.words(handid)
        for name, idx in ordered:
            item = modelrow[idx]
            set_tint(item, net_f, ROW_TINT)
            item.setToolTip(annotation_tip if name == "Annotations" and annotation_tip else tip)

        self.model.appendRow(modelrow)

    _GAME_NAMES = {
        "holdem": "HE",
        "6_holdem": "6HE",
        "omahahi": "O",
        "omahahilo": "O8",
        "5_omahahi": "5O",
        "5_omaha8": "5O8",
        "6_omahahi": "6O",
        "cour_hi": "C",
        "cour_hilo": "C8",
        "razz": "Razz",
        "studhi": "Stud",
        "studhilo": "Stud8",
        "27_1draw": "27SD",
        "27_3draw": "27TD",
        "a5_3draw": "A5TD",
        "badugi": "Badugi",
        "fusion": "Fusion",
    }
    _LIMIT_NAMES = {"nl": "NL", "pl": "PL", "fl": "FL", "cn": "CN", "cp": "CP"}
    _POSITION_NAMES = {
        "S": "SB",
        "B": "BB",
        "0": "BTN",
        "1": "CO",
        "2": "HJ",
        "3": "LJ",
        "4": "MP",
        "5": "MP",
        "6": "UTG",
        "7": "UTG",
        "8": "Other",
        "9": "Unknown",
    }

    def _format_game(self, hand) -> str:
        cat = hand.gametype.get("category", "")
        lim = hand.gametype.get("limitType", "")
        return f"{self._LIMIT_NAMES.get(lim, str(lim).upper())}{self._GAME_NAMES.get(cat, cat)}"

    def _format_position(self, pos) -> str:
        return self._POSITION_NAMES.get(str(pos), str(pos))

    @staticmethod
    def _format_splash(splash, splash_won, currency: str) -> str:
        """Format the room drop and, when present, the hero's collected share."""
        try:
            drop_text = format_currency(Decimal(str(splash)) / 100, currency)
            if splash_won:
                won_text = format_currency(splash_won, currency)
                return f"{drop_text} ({won_text} won)"
            return drop_text
        except (TypeError, ValueError, ArithmeticError):
            return ""

    def _format_datetime(self, hand) -> str:
        st = getattr(hand, "startTime", None)
        if not st:
            return ""
        try:
            return format_utc_datetime(st)
        except (AttributeError, TypeError, ValueError):
            return str(st)

    def _build_favorite_filters(self) -> None:
        """The one review filter and the tag filter, next to the other quick filters (#976)."""
        # The applied filter and the one being edited, kept apart so a tick in the
        # picker's list is not a query: the population is read once, for the applied
        # filter, when the list closes or a state is chosen (#951).
        self.review_filter = ReviewFilterDraft()
        self.review_bar = ReviewStateBar(state=self.review_filter.applied.state)
        self.review_bar.stateChanged.connect(self._review_state_chosen)
        # The same picker the Replayer's pane and the bookmark dialog use (#1083), in
        # its filter variant: the tags with their icons, ANY/ALL and a clear action.
        self.flag_tags = TagPicker(mode=FILTER, label=_("Tags"))
        self.flag_tags.setToolTip(_("Filter: favorite hands by tag"))
        self.flag_tags.setAccessibleName(_("Tag filter"))
        self.flag_tags.aboutToOpen.connect(self._refresh_tag_filter)
        self.flag_tags.tagToggled.connect(self._tag_filter_toggled)
        self.flag_tags.modeChanged.connect(self._set_tag_mode)
        self.flag_tags.clearRequested.connect(self._clear_tag_filter)
        self.flag_tags.manageRequested.connect(self.manage_tags)
        self.flag_tags.popupOpenChanged.connect(self._tag_filter_popup_changed)

    def _refresh_tag_filter(self) -> None:
        """Read the catalogue once, when the filter opens, and mark what it filters by."""
        try:
            tags = HandBookmarkRepository(self.db).list_tags()
        except Exception:  # noqa: BLE001 - the list just opens empty
            log.exception("Could not read the tags")
            self.db.rollback()
            tags = []
        self.flag_tags.set_catalog(tags, sorted(self.review_filter.draft.tag_ids))
        self.flag_tags.set_tag_mode(self.review_filter.draft.tag_mode)

    def _review_state_chosen(self, state: str) -> None:
        """One of the four states was chosen: it applies at once, it is one choice."""
        self.review_filter.edit_state(state)
        self._apply_review_filter()

    def _tag_filter_toggled(self, tag_id: int, checked: bool) -> None:
        """Edit the draft filter by one tag; the picker's own summary follows it.

        Nothing is queried here: a person choosing four tags would otherwise read
        the population four times, and the page they end on would be whichever read
        came back last (#951). The read happens when the list closes.
        """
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
        """Drop every selected tag at once, and show the wider population again.

        Clearing is an explicit action with its own button, not a tick in a list
        still being edited, so it applies immediately: leaving the wider population
        unread until the list closes would show hands that no longer match.
        """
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
        """Read the population for the applied filter, once, when the draft changed.

        Deciding the filter here, before any query, is what makes the population the
        one the query describes rather than what one page happened to hold: the ids
        the sidebar and these filters match are read as a whole and paged afterwards.
        """
        applied = self.review_filter.apply()
        if applied is None:
            return
        if getattr(self, "_external_hand_selection", False):
            # A selection sent from another tab is not this viewer's query; it keeps
            # its hands until the next load (#976).
            return
        self.loadHands(None)

    # -- tagging the selected hands (#976) ---------------------------------
    def _build_row_tag_control(self) -> None:
        """The one tag picker of #1083, acting on the hands selected in the table.

        The context menu opens this same control on the hand it was asked about, so
        a hand is tagged identically from the row and from the menu and there is no
        second, text-only picker (#976). It stays disabled until a row is selected:
        tagging names the hands it applies to, never "whatever is on screen".
        """
        # Compact: the pager row already holds eighteen controls and is wider than a
        # small window (#976, #1088), so this one is the tag icon and its arrow, and
        # what the selection carries is in its tooltip and its accessible name.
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

    def _annotation_row(self) -> QWidget:
        """The review filter and the tag pickers, on their own row above the paging (#976).

        They were appended to the paging row first, and the four review states plus the
        two pickers then pushed the flag checkboxes past the right edge of a 1400px
        window -- a wider row than the one #976 replaced. On their own row the paging
        controls keep the width they had, the annotation controls are all in view, and a
        window too narrow for either row scrolls that row rather than shaving a control.
        """
        row = QWidget()
        row.setObjectName("handViewerAnnotationRow")
        box = QHBoxLayout()
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.review_bar)
        box.addWidget(self.flag_tags)
        box.addWidget(self.row_tags)
        box.addStretch(1)
        row.setLayout(box)
        row.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        return row

    def selected_hand_ids(self) -> list[int]:
        """The hands explicitly selected in the table, in the order they are shown.

        A row selection is what a tag action applies to. Ctrl+click adds a hand to
        it, so tagging three hands is one action rather than three (#976).
        """
        selection = self.view.selectionModel()
        if selection is None:
            return []
        ids: list[int] = []
        column = self.colnum["HandId"]
        # The rows the selection covers, whatever shape it has: a whole-row click,
        # Ctrl+click on another row, or a block dragged across two columns (#976).
        for index in selection.selectedIndexes():
            cell = index.sibling(index.row(), column)
            with contextlib.suppress(TypeError, ValueError):
                hand_id = int(cell.data())
                if hand_id not in ids:
                    ids.append(hand_id)
        return ids

    def _tag_hands(self) -> list[int]:
        """The hands the tag control acts on: those a menu named, else the selection."""
        pending = getattr(self, "_pending_tag_hands", None)
        return list(pending) if pending else self.selected_hand_ids()

    def _selection_changed(self, *_args) -> None:
        """Follow the selection: the tag control is live when handles, and says what they carry."""
        control = getattr(self, "row_tags", None)
        if control is None:
            return
        # The targets, not the selection alone: the list is a child of the control, so
        # disabling the control while a menu's hand is being tagged, or while a reload
        # drops the selection behind the open list, would leave a list that ignores clicks.
        control.setEnabled(bool(self._tag_hands()))
        self._say_what_the_targets_carry()

    def _say_what_the_targets_carry(self) -> None:
        """Mark the tags every target carries, from the metadata the column holds.

        A tag is shown as set only when *every* hand the control acts on carries it:
        a hand with no bookmark carries none, so it shares none with the others, and
        a toggle then adds the tag instead of removing it from the one that has it
        (#976). Called wherever the metadata or the targets change.
        """
        control = getattr(self, "row_tags", None)
        if control is None:
            return
        control.set_assigned(shared_tag_ids([self.annotation_column.tag_ids(hand_id) for hand_id in self._tag_hands()]))

    def _refresh_row_tags(self) -> None:
        """Read the catalogue once, when the picker opens, and mark what the hands carry."""
        try:
            tags = HandBookmarkRepository(self.db).list_tags()
        except Exception:  # noqa: BLE001 - the list just opens empty
            log.exception("Could not read the tags")
            self.db.rollback()
            tags = []
        hands = self._tag_hands()
        self.row_tags.set_catalog(tags, shared_tag_ids([self.annotation_column.tag_ids(hand_id) for hand_id in hands]))

    def _tag_popup_changed(self, open_: bool) -> None:
        """Keep the hands the list was opened for until it leaves the screen.

        Every toggle belongs to the hands the list was opened on, whatever the
        selection does meanwhile. A reload the tags asked for waits for the close, so
        several tags can be set in one go with a review filter on.
        """
        self._pending_tag_hands = (self._tag_hands() or None) if open_ else None
        self._selection_changed()
        if not open_ and self._population_due:
            self._population_due = False
            QTimer.singleShot(0, self._refresh_filtered_population)

    def _open_row_tags(self, hands: list[int], anchor: QPoint | None = None) -> None:
        """Open the tag picker on ``hands``, at the row a menu was opened on.

        ``anchor`` is a global point, so a menu can place the popup at the hand it
        was opened on rather than at a control elsewhere in the toolbar.
        """
        self._pending_tag_hands = [int(hand_id) for hand_id in hands] or None
        self._selection_changed()
        # From a menu the popup has to wait for the menu to leave the screen, or
        # the menu closing takes the popup with it.
        QTimer.singleShot(0, partial(self.row_tags.show_popup, anchor))

    def _assign_tag_to_targets(self, tag_id: int, checked: bool) -> None:
        """Add or remove one tag on every hand the control acts on, then repaint them.

        Tagging a stored hand that was never bookmarked also favorites it, as the
        picker of #1083 does, and the row shows the star as soon as the write is
        committed -- the change is never silent (#976).
        """
        self.annotations.assign_tag(tag_id, checked)

    def _create_tag_for_targets(self, name: str) -> None:
        """Create the tag typed in the picker and put it on the hands the control acts on."""
        self.annotations.create_tag(name)

    def _clear_tags_of_targets(self) -> None:
        """Remove every tag from the hands the control acts on; the favorites stay."""
        self.annotations.clear_tags()

    def _favorite_filter_values(self) -> dict[str, Any]:
        """The applied review filter, as the values ``build_bookmark_clauses`` reads."""
        draft = getattr(self, "review_filter", None)
        if draft is None:
            return {"marked": "all", "review": REVIEW_ALL, "tag_ids": [], "tag_mode": "any"}
        return draft.applied.bookmark_values()

    def manage_tags(self) -> None:
        """Open the tag list; the hands on screen are re-read afterwards.

        A rename or a deletion changes what the rows show without changing which
        hands match, so the page's metadata is read again (two statements) before
        the population is, when it is (#976).
        """
        self.annotations.manage_tags(self._after_tag_manager)
        filter_changed = self._reload_after_tag_change()
        self._refresh_tag_filter()
        self._reload_page_annotations()
        self._refresh_filtered_population(force=filter_changed)

    def _after_tag_manager(self) -> None:
        """Nothing here: this viewer re-reads its page and its population right after."""

    def _reload_after_tag_change(self) -> bool:
        """A deleted tag must not stay in the filter; True when the filter lost one.

        The caller decides whether to reload: once the last selected tag is dropped no
        filter looks active any more, yet the hands on screen are still the tagged subset.
        """
        try:
            known = {tag.id for tag in HandBookmarkRepository(self.db).list_tags()}
        except Exception:  # noqa: BLE001 - keep the filter as it is
            log.exception("Could not read the tags")
            self.db.rollback()
            return False
        stale = set(self.review_filter.draft.tag_ids) - known
        if stale:
            surviving = self.review_filter.draft
            for tag_id in sorted(stale):
                surviving = surviving.without_tag(tag_id)
            # A deleted tag cannot narrow anything: it leaves both the draft and the
            # applied filter, and the population is read again for what is left, so
            # the rows on screen are never a subset of a filter that no longer exists.
            self.review_filter.draft = surviving
            self.review_filter.applied = surviving
            self._relabel_tag_filter()
        # Read from the set as it was found: emptying it above must not turn a filter
        # that just lost its last tag into "nothing changed", which would leave the
        # narrowed rows on screen under a filter that no longer exists (#976).
        return bool(stale)

    def edit_hand_tags(self, hand_id: int) -> bool:
        """Choose the tags of a favorite hand; True when they were saved."""
        return self.annotations.edit_tags(hand_id)

    def edit_hand_note(self, hand_id: int) -> bool:
        """Edit the private note of a favorite hand; True when it was saved."""
        return self.annotations.edit_note(hand_id)

    def set_hand_review(self, hand_id: int, status: str) -> bool:
        """Mark a favorite hand reviewed or to review; the bookmark itself stays."""
        return self.annotations.set_reviewed(hand_id, status)

    def _favorite_filters_active(self) -> bool:
        draft = getattr(self, "review_filter", None)
        return bool(draft is not None and draft.applied.narrowing)

    def _refresh_filtered_population(self, *, force: bool = False) -> None:
        """Read the hands again when a favorite change can alter who matches the filters.

        With "To review" selected, a hand just marked reviewed no longer belongs; paging
        and replay navigation must not keep walking through it. A selection sent by the
        Session Viewer or the Results calendar is not this viewer's own query, and the
        quick filters never applied to it: it is kept as it is, with its hero mapping.
        ``force`` reloads even with no filter left, for a filter that was just emptied.
        While the tag list is open the reload waits for it to close.
        """
        control = getattr(self, "row_tags", None)
        if not force and control is not None and control.popup_open:
            self._population_due = True
            return
        if (force or self._favorite_filters_active()) and not getattr(self, "_external_hand_selection", False):
            self.loadHands(None)

    # -- the shared annotation actions (#976) ------------------------------
    def _annotation_targets(self) -> list[int]:
        """The hands the row picker acts on: those a menu named, else the selection."""
        pending = getattr(self, "_pending_tag_hands", None)
        return list(pending) if pending else self.selected_hand_ids()

    def _annotation_selection(self) -> list[int]:
        """The hands an explicit selection names, in the order they are shown."""
        return self.selected_hand_ids()

    def _annotation_refreshed(self, hands: list[int]) -> None:
        """Re-read and repaint the rows an annotation edit touched."""
        self.refresh_annotations(hands)

    def _annotation_population_changed(self) -> None:
        """The edit can change who matches the review filter: read the hands again."""
        self._refresh_filtered_population()

    def _annotation_status(self, text: str) -> None:
        """Say something in this viewer's own status line."""
        self._set_search_status(text)

    def _annotation_open_tags(self, hands: list[int], anchor: QPoint | None = None) -> None:
        """Open the shared picker on ``hands``, at the point a menu was opened on."""
        self._open_row_tags(hands, anchor)

    # -- the annotations column (#976) -------------------------------------
    @property
    def _bookmarked(self) -> frozenset[int]:
        """The favorites among the page's hands, as the shared annotations column holds them."""
        column = getattr(self, "annotation_column", None)
        return frozenset() if column is None else column.bookmarked

    def _load_annotations(self, hand_ids: list[Any]) -> None:
        """Read the annotations of ``hand_ids`` for the page, in one bounded read (#976).

        Two statements whatever number of rows the page holds, and nothing per row:
        the rows built afterwards read their star, tags, note mark and review state
        from what this filled in.
        """
        self.annotation_column.load(hand_ids)

    def _flags_with_bookmark(self, hand_id: Any, flags: str) -> str:
        """The Flags cell: the hand's own facts, and the star only while no column shows it."""
        return self.annotation_column.flags_text(hand_id, flags)

    def _annotation_item(self, hand_id: int) -> QStandardItem:
        """The Annotations cell of one hand, from the page metadata and never a query."""
        return self.annotation_column.item(hand_id)

    def _refresh_annotation_row(self, hand_id: int) -> None:
        """Repaint the Flags and Annotations cells of ``hand_id``, if it is on screen."""
        row = self.annotation_column.row_of(int(hand_id))
        if row is not None:
            self.annotation_column.repaint_row(row, int(hand_id))

    def refresh_annotations(self, hand_ids: list[int]) -> None:
        """Re-read the annotations of ``hand_ids`` and repaint their rows (#976).

        What a batch, a menu or another tab changed lands here: the hands it touched
        are read again in two statements for the lot, and only the rows it names are
        repainted -- the rest of the page is left exactly as it was.
        """
        self.annotation_column.refresh(hand_ids)
        # The edit changed what the hands carry, so the control that acts on them says
        # the new shared set rather than the one it was opened with (#976).
        self._say_what_the_targets_carry()

    def _reload_page_annotations(self) -> None:
        """Read the page's annotations again and repaint it, after a catalogue change."""
        self.annotation_column.reload_page(
            self.all_handids[self.page * self.page_size : (self.page + 1) * self.page_size]
        )

    def _refresh_annotation_cells(self) -> None:
        """Repaint the Flags and Annotations cells of the whole page."""
        self.annotation_column.repaint_page()

    def toggle_favorite(self, hand_id: int) -> bool | None:
        """Add or remove ``hand_id`` from the favorites and refresh its row.

        Removing a favorite that holds a note, tags, a review status or an unsaved
        draft asks first and names what would go (#1081): the single-hand route
        used to delete them on the same click that removed the star, while the
        Replayer's pane asked. The question carries this hand's identity, so a
        confirmation left open across a reload or the next hand cannot land on
        another one.

        Returns whether it is now a favorite, or None when the change failed or was
        abandoned because the annotations changed while the user was asked.
        """
        return self.annotations.toggle_favorite(hand_id)

    def _on_annotations_changed(self, hand_id: int) -> None:
        """The replayer's review pane changed ``hand_id``: re-read that hand's annotations."""
        self.refresh_annotations([int(hand_id)])
        self._refresh_filtered_population()

    def _hand_flags(self, hand) -> str:
        flags: list[str] = []
        try:
            rit = int(hand.runItTimes)
        except (TypeError, ValueError):
            rit = 0
        bomb_pot = bool(getattr(hand, "bombPot", 0))
        if rit >= 2 and bomb_pot:
            flags.extend(("BOMB", "2xB"))
        elif rit >= 2:
            flags.append(f"RIT×{rit}")
        elif bomb_pot:
            flags.append("BOMB")
        cashed = bool(getattr(hand, "cashedOut", False))
        allin = False
        for acts in hand.actions.values():
            for a in acts:
                if len(a) > 1 and a[1] == "cashout":
                    cashed = True
                if a and isinstance(a[-1], bool) and a[-1]:
                    allin = True
        if cashed:
            flags.append("CO$")
        if allin:
            flags.append("AI")
        if getattr(hand, "shown", None):
            flags.append("SD")
        return " ".join(flags)

    def appearance_changed(self, change) -> None:
        """Redraw the list and its preview with the cards just saved (#1820)."""
        from fpdb_3_legacy.hand_preview import follow_appearance  # noqa: PLC0415  # hand_preview imports GuiReplayer

        follow_appearance(self, deck_preferences.HAND_VIEWER, change)

    def rerender_card_cells(self) -> None:
        """Draw every card cell again with ``cardImages``, in place: rows, sort and selection stay."""
        from fpdb_3_legacy.hand_preview import CARD_RUNS_ROLE  # noqa: PLC0415  # hand_preview imports GuiReplayer

        hole_column, board_column = self.colnum["Street0"], self.colnum["Street1-4"]
        for row in range(self.model.rowCount()):
            hole = self.model.item(row, hole_column)
            if hole is not None:
                hole.setData(self.render_cards(hole.data(Qt.ItemDataRole.UserRole + 1)), Qt.ItemDataRole.DecorationRole)
            board = self.model.item(row, board_column)
            if board is not None:
                runs = board.data(CARD_RUNS_ROLE)
                if not isinstance(runs, list):
                    runs = [str(board.data(Qt.ItemDataRole.UserRole + 1) or "").split()]
                board.setData(self.render_boards(runs), Qt.ItemDataRole.DecorationRole)

    def render_boards(self, runs):
        """Render one or more run boards stacked vertically (run-it-twice/three)."""
        runs = [r for r in runs if r] or [["0x"]]
        card_width, card_height, gap = 30, 42, 3
        max_cards = max(len(r) for r in runs)
        width = card_width * max_cards
        height = card_height * len(runs) + gap * (len(runs) - 1)
        pixbuf = QPixmap(width, height)
        pixbuf.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixbuf)
        y = 0
        for run in runs:
            x = 0
            for c in run:
                painter.drawPixmap(x, y, self.cardImages[Card.encodeCard(c)])
                x += card_width
            y += card_height + gap
        painter.end()
        return pixbuf

    def _hand_tooltip(self, hand, hero, won, net) -> str:
        lines = [
            f"{hand.sitename} #{hand.handid}",
            f"{self._format_game(hand)} {hand.getStakesAsString()}",
        ]
        combo = (getattr(hand, "showdownStrings", {}) or {}).get(hero)
        if combo:
            lines.append(f"Hero: {combo}")
        currency = str(hand.gametype.get("currency", "USD"))
        try:
            lines.append(f"Won {format_currency(won, currency)}  ·  Net {format_currency(net, currency)}")
        except (TypeError, ValueError):
            pass
        return "\n".join(lines)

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
            favorite_action = m.addAction(
                _("Remove from favorites") if hand_id in self._bookmarked else _("Add to favorites")
            )
            if favorite_action is not None:
                favorite_action.triggered.connect(partial(self.toggle_favorite, hand_id))
            # Tagging is offered for every stored hand: a tag link lives in a
            # bookmark, so tagging an unmarked hand favorites it, visibly (#976).
            self._add_annotation_actions(m, hand_id, event.globalPos())
            m.addSeparator()
            add_share_actions(m, hand, self)
            m.addSeparator()
            add_review_action(m, hand, self, fpdb_hand_id=hand_id, config=self.config)
            add_batch_review_action(m, self.hands_in_view, self)
            m.addSeparator()
        add_batch_actions(m, self)
        m.addSeparator()
        # The rows as a table: copy and CSV/TSV, like the other stats tables (#944).
        add_export_actions(m, self.view)
        # A QContextMenuEvent has globalPos(), not the pointer events' globalPosition():
        # calling that raised inside the override, which Qt swallowed, so no menu (#938).
        m.exec(event.globalPos())

    def _menu_hands(self, hand_id: int) -> list[int]:
        """The hands a menu acts on: the whole explicit selection the row is part of."""
        return self.annotations.menu_hands(hand_id)

    def _add_annotation_actions(self, menu: QMenu, hand_id: int, anchor: QPoint | None = None) -> None:
        """Tags for any hand, then the note and review status a favorite holds (#976).

        The tags entry opens the shared picker of #1083 on the hand the menu was
        opened on -- or on every hand of an explicit selection it belongs to --
        while the note and the review mark need a bookmark that already exists.
        """
        self.annotations.add_to_menu(menu, hand_id, anchor)

    def _review_status_of(self, hand_id: int) -> str | None:
        """The review status the page's annotations hold, never a query per menu."""
        return self.annotations.review_status_of(hand_id)

    def hands_in_view(self) -> list[Any]:
        """The hands the filters leave on screen, in the order shown (#448)."""
        column = self.colnum["HandId"]
        hands = []
        for row in range(self.filterModel.rowCount()):
            hand = self.hands.get(int(self.filterModel.index(row, column).data()))
            if hand is not None:
                hands.append(hand)
        return hands

    def filter_cards_cb(self, card) -> None:
        if hasattr(self, "hands"):
            self.filterModel.invalidateFilter()

    def is_row_in_card_filter(self, rownum):
        """Returns true if the cards of the given row are in the card filter."""
        # Does work but all cards that should NOT be displayed have to be clicked.
        card_filter = self.filters.getCards()

        # if the filter is not active, show all hands
        if not card_filter:
            return True

        hcs = self.model.data(
            self.model.index(rownum, self.colnum["Street0"]),
            Qt.ItemDataRole.UserRole + 1,
        ).split(" ")

        if "0x" in hcs:  # if cards are unknown return True
            return True

        gt = self.model.data(self.model.index(rownum, self.colnum["Game"]), Qt.ItemDataRole.UserRole)

        if gt not in ("holdem", "omahahi", "omahahilo"):
            return True

        # Holdem: Compare the real start cards to the selected filter (ie. AhKh = AKs)
        value1 = Card.card_map[hcs[0][0]]
        value2 = Card.card_map[hcs[1][0]]
        idx = Card.twoStartCards(value1, hcs[0][1], value2, hcs[1][1])
        abbr = Card.twoStartCardString(idx)

        # if the filter is active, only show hands that are in it.
        return card_filter.get(abbr, False)

    def row_activated(self, index, *, preview_position=None) -> None:
        try:
            hand_id = int(index.sibling(index.row(), self.colnum["HandId"]).data())
            # Every loaded hand, not the bounded cache: the replayer rebuilds each
            # hand from the database, so its Up/Down reach hands the cache forgot.
            # In the order the table shows them, so Up/Down follow the sort (#941).
            handlist = self.displayed_hand_ids()
            hand_index = handlist.index(hand_id)

            if getattr(self, "replayer", None) is not None and self.replayer.isVisible():
                self.replayer.handlist = handlist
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
            self.replayer.annotations_changed.connect(self._on_annotations_changed)
            if preview_position is None:
                self.replayer.play_hand(hand_index)
            else:
                self.replayer.play_hand(hand_index, preview_position=preview_position)
            self.replayer.raise_()
            self.replayer.activateWindow()
        except Exception as exc:
            log.exception("Unable to open hand replayer")
            QMessageBox.critical(self, "FPDB Replayer", f"Unable to open hand replayer:\n{exc}")

    def importhand(self, handid=1):
        h = Hand.hand_factory(handid, self.config, self.db)

        # The hero named by the tab that sent the hands, else this tab's filters' hero.
        h.hero = self._sent_hero(handid, h) or self.filters.get_hero_for_site(h.sitename, h)
        if h.hero is None:
            log.warning(f"No hero found for site {h.sitename}")
        return h

    def _sent_hero(self, handid, hand) -> str | None:
        """The hero another tab named for hand ``handid``, if it played the hand."""
        name = self.sent_heroes.get(handid)
        players = {player[1] for player in getattr(hand, "players", []) if len(player) > 1}
        return name if name in players else None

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

    # Launch the hand viewer GUI like the original
    config = Configuration.Config()

    settings = {}

    settings.update(config.get_db_parameters())
    settings.update(config.get_import_parameters())
    settings.update(config.get_default_paths())

    from PySide6.QtWidgets import QMainWindow

    app = QApplication([])
    sql = SQL.Sql(db_server=settings["db-server"])
    main_window = QMainWindow()
    i = GuiHandViewer(config, sql, main_window)
    main_window.setCentralWidget(i)
    main_window.show()
    main_window.resize(1400, 800)
    app.exec()
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
