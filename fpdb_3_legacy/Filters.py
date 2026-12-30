#!/usr/bin/env python
"""Filters module for FPDB data filtering interface.

Provides a comprehensive filtering system for poker data analysis with support for:
- Site selection (PokerStars, Winamax, etc.)
- Game variants (Hold'em, Omaha, Stud, etc.)
- Date ranges and player selection
- Betting limits and position filters
- Modern UI with qt_material theme integration
"""

from __future__ import annotations

import inspect
import itertools
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QDate, QDateTime, QEvent, Qt, QTime, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QBoxLayout,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import SQL, Card, Configuration, Database
from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.active_filter_bar import ActiveFilterBar
from fpdb_3_legacy.all_rooms import ALL_ROOMS, all_rooms_profile
from fpdb_3_legacy.filter_checkbox_mirror import CheckboxMirror
from fpdb_3_legacy.filter_chips import Chip, period_chip, range_chip, selection_chip
from fpdb_3_legacy.filter_density import metrics_for
from fpdb_3_legacy.filter_model import FilterState, PeriodValue, RangeValue, Scope, Selection, capabilities_from_display
from fpdb_3_legacy.filter_model.controller import ApplyRequest, FilterController, LoadStatus
from fpdb_3_legacy.filter_model.definitions import definition as criterion_definition
from fpdb_3_legacy.filter_model.state import Mode, default_value
from fpdb_3_legacy.filter_options import UNKNOWN_BUYIN_KEY, buyin_option, stake_option
from fpdb_3_legacy.filter_presentation import period_label
from fpdb_3_legacy.filter_preset_bar import PresetBar
from fpdb_3_legacy.filter_presets import PresetEdit, PresetRepository, criterion_title
from fpdb_3_legacy.filter_row import CollapsibleGroup, LabeledRow, ResponsiveButtons, WrappingButton
from fpdb_3_legacy.filter_sidebar_collapse import SidebarCollapse
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.phh_import import PHH_SITE_ID, PHH_SITE_NAME, phh_source_players
from fpdb_3_legacy.stake_keys import UNKNOWN_BIG_BLIND_KEY, parse_stake_keys

if __name__ == "__main__":
    Configuration.set_logfile("fpdb-log.txt")
log = get_logger("filter")

# Constants for UI thresholds
MIN_ITEMS_FOR_CONTROLS = 2  # Minimum number of items to show control buttons
# Native clients can store ante/all-in hands without a standard seat position.
# Keep these values selectable so those hands are not silently excluded.
POSITION_FILTER_VALUES = (0, 1, 2, 3, 4, 5, 6, 7, "S", "B", 8, 9)
ICONS_DIR = Path(__file__).parent.parent / "icons"
ROOM_WEB_LOGOS_DIR = ICONS_DIR / "room_logos"
ROOM_ICON_FILES = {
    "betonline": "betonline.png",
    "betonlineag": "betonline.png",
    "betonlinepoker": "betonline.png",
    "boss": "boss.ico",
    "bovada": "bovada.png",
    "bwin": "party.png",
    "bwindepoker": "party.png",
    "bwinespoker": "party.png",
    "bwinfrpoker": "party.png",
    "bwinitpoker": "party.png",
    "bwinpoker": "party.png",
    "cake": "cake.jpg",
    "cakepoker": "cake.jpg",
    "enet": "enet.png",
    "entraction": "entraction.png",
    "everygame": "cake.jpg",
    "everygamepoker": "cake.jpg",
    "everleaf": "everleaf.png",
    "fulltilt": "ft.svg",
    "fulltiltpoker": "ft.svg",
    "ggpoker": "gg.png",
    "ipoker": "ipoker.png",
    "kingsclub": "kingsclub.png",
    "merge": "merge.png",
    "microgaming": "microgaming.png",
    "pacific": "pacific.png",
    "partypoker": "party.png",
    "partypokereu": "party.png",
    "partypokerfr": "party.png",
    "partypokerit": "party.png",
    "partypokeres": "party.png",
    "partypokerde": "party.png",
    "partypokernj": "party.png",
    "partypokerpt": "party.png",
    "partypokercom": "party.png",
    "pkr": "pkr.png",
    "pokerstars": "ps.svg",
    "pokerstarscom": "ps.svg",
    "pokerstarsde": "ps.svg",
    "pokerstarseu": "ps.svg",
    "pokerstarses": "ps.svg",
    "pokerstarsfr": "ps.svg",
    "pokerstarsit": "ps.svg",
    "pokerstarspt": "ps.svg",
    "sealswithclubs": "swc.png",
    "winamax": "wina.svg",
    "winningpoker": "winning.png",
}


def tourney_buyin_key(buyin: int, fee: int, currency: str | None) -> str:
    """Encode a tournament buy-in identity without losing its currency."""
    return f"{buyin},{fee},{currency or ''}"


def parse_tourney_buyin_key(value: str) -> tuple[int, int, str]:
    """Decode a tournament buy-in key, accepting the historical two-part form."""
    buyin, fee, *currency = value.split(",")
    return int(buyin), int(fee), currency[0] if currency else ""


ROOM_ICON_NETWORK_HINTS = (
    (("pokerstars",), "ps.svg"),
    (("party", "bwin", "borgata", "empire", "gamebookers", "intertops", "pokerroom", "wptpoker", "wpt"), "party.png"),
    (
        (
            "cake",
            "everygame",
            "juicystakes",
            "redstar",
            "sportsbetting",
            "tigergaming",
            "doylesroom",
            "poker4ever",
            "playersonly",
            "sunpoker",
        ),
        "cake.jpg",
    ),
    (("betonline",), "betonline.png"),
    (("americascardroom", "acrpoker", "blackchippoker", "truepoker", "yapoker"), "winning.png"),
    (("pacificpoker",), "pacific.png"),
)
ROOM_ICON_BADGE_COLORS = (
    "#2f80ed",
    "#00a86b",
    "#d45b9f",
    "#f2994a",
    "#8b5cf6",
    "#14b8a6",
    "#ef4444",
    "#64748b",
)
ROOM_ICON_CACHE: dict[str, QIcon] = {}


def _site_icon_key(site: str) -> str:
    normalized = unicodedata.normalize("NFKD", site)
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
    return "".join(character for character in ascii_name.lower() if character.isalnum())


def resolve_site_icon_path(site: str) -> Path | None:
    site_key = _site_icon_key(site)
    for suffix in (".png", ".jpg", ".jpeg", ".svg"):
        web_logo_path = ROOM_WEB_LOGOS_DIR / f"{site_key}{suffix}"
        if web_logo_path.exists():
            return web_logo_path

    icon_file = ROOM_ICON_FILES.get(site_key)
    if not icon_file:
        for hints, hinted_icon_file in ROOM_ICON_NETWORK_HINTS:
            if any(hint in site_key for hint in hints):
                icon_file = hinted_icon_file
                break

    if not icon_file:
        return None

    icon_path = ICONS_DIR / icon_file
    return icon_path if icon_path.exists() else None


def _site_icon_badge_text(site: str) -> str:
    ignored_words = {"ag", "casino", "com", "de", "es", "eu", "fr", "it", "nj", "poker", "pt"}
    normalized = unicodedata.normalize("NFKD", site)
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
    words = [
        "".join(character for character in word if character.isalnum())
        for word in ascii_name.replace(".", " ").replace("-", " ").split()
    ]
    words = [word for word in words if word and word.lower() not in ignored_words]
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return "".join(word[0] for word in words[:2]).upper()


def _build_generated_site_icon(site: str) -> QIcon:
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)

    site_key = _site_icon_key(site)
    color_index = sum(ord(character) for character in site_key) % len(ROOM_ICON_BADGE_COLORS)
    background_color = QColor(ROOM_ICON_BADGE_COLORS[color_index])

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(background_color)
    painter.setPen(QColor("#d8e6f3"))
    painter.drawRoundedRect(2, 2, 44, 44, 10, 10)
    painter.setPen(QColor("#ffffff"))
    font = QFont()
    font.setBold(True)
    font.setPointSize(15 if len(_site_icon_badge_text(site)) == 2 else 18)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, _site_icon_badge_text(site))
    painter.end()

    return QIcon(pixmap)


def resolve_site_icon(site: str) -> QIcon:
    site_key = _site_icon_key(site)
    if site_key in ROOM_ICON_CACHE:
        return ROOM_ICON_CACHE[site_key]

    icon_path = resolve_site_icon_path(site)
    icon = QIcon(str(icon_path)) if icon_path else _build_generated_site_icon(site)
    ROOM_ICON_CACHE[site_key] = icon
    return icon


#: Stands in for "as many as you like" when a callback declares ``*args``.
UNLIMITED_POSITIONAL = sys.maxsize


def _accepted_positional_count(callback: Any) -> int:
    """How many positional arguments ``callback`` can be given.

    A callable whose signature cannot be read is assumed to want none, which is
    the safe end: an argument too few raises where the callback is defined, an
    argument too many raises at the button.
    """
    try:
        parameters = inspect.signature(callback).parameters.values()
    except (TypeError, ValueError):
        return 0
    count = 0
    for parameter in parameters:
        if parameter.kind is parameter.VAR_POSITIONAL:
            return UNLIMITED_POSITIONAL
        if parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD):
            count += 1
    return count


def _window_bounds(day_start: float, start: date, end: date) -> tuple[str, str]:
    """The UTC bounds a query binds for an inclusive local date range (#942).

    ``day_start`` is the hour the poker day starts at: a hand played at 02:00 belongs to
    the previous day, so both bounds move by that many hours before they become UTC.
    """
    offset = int(day_start * 3600)
    adj_t1 = QDateTime(QDate(start.year, start.month, start.day), QTime(0, 0, 0)).addSecs(offset)
    adj_t2 = QDateTime(QDate(end.year, end.month, end.day), QTime(0, 0, 0)).addSecs(offset + 24 * 3600 - 1)
    return (
        adj_t1.toUTC().toString("yyyy-MM-dd HH:mm:ss"),
        adj_t2.toUTC().toString("yyyy-MM-dd HH:mm:ss"),
    )


def _query_window(host: Any) -> tuple[str, str]:
    """The date window a filter host covers now, as the UTC bounds a query binds.

    The relative presets are refreshed first, so "Today" is the poker day as of this
    load. The host is read through ``getattr``: the preset tests drive a duck-typed
    object that carries the dates and the day start but none of the widget's methods.
    """
    refresh = getattr(host, "_refresh_relative_preset", None)
    if callable(refresh):
        refresh()
    return _window_bounds(host.day_start, host.start_date.date().toPython(), host.end_date.date().toPython())


@dataclass
class PresetOutcome:
    """What applying a saved state could not do: said to the user, never dropped silently."""

    unsupported: list[str] = field(default_factory=list)  # criteria this report has no control for
    unavailable: dict[str, list[str]] = field(default_factory=dict)  # saved values no longer offered


class Filters(QWidget):
    """Main filtering widget for FPDB data analysis.

    Provides comprehensive filtering capabilities for poker data including:
    - Site and game selection
    - Date range filtering
    - Player and position filters
    - Betting limits and currency selection
    """

    _sidebar_fit_pending = False  # a _fit_sidebar_now is queued (#946)

    controlsRebuilt = Signal()  # noqa: N815
    appliedChanged = Signal()  # noqa: N815 - the population shown above the results is new (#951)
    apply_button: int | None = None  # 1 or 2: the button that loads the report; None until a report says
    _applied_chips: tuple[Chip, ...] | None = None  # chips of the population on screen, None when it is not ours
    _pending_refresh: QTimer | None = None  # looks once at the pending state, after a burst of edits
    _controller: FilterController | None = None
    last_request: ApplyRequest | None = None
    _in_callback: ApplyRequest | None = None  # the request of the button callback running now
    _load_chips: tuple[int, tuple[Chip, ...]] | None = None  # chips of that request, by generation
    _prepared: tuple[FilterState, str, Any] | None = None  # a population to load instead of the draft
    missing_values: dict[str, tuple[str, ...]]  # values the database no longer offers, by criterion

    def showEvent(self, event) -> None:  # noqa: N802 # pylint: disable=invalid-name  # Qt override
        super().showEvent(event)
        self._fit_sidebar()

    def changeEvent(self, event) -> None:  # noqa: N802 # pylint: disable=invalid-name  # Qt override
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit_sidebar()

    def _fit_sidebar(self) -> None:
        """Fit the sidebar once the layout has taken the new font (next event-loop turn)."""
        if not getattr(self, "_sidebar_fit_pending", False):
            self._sidebar_fit_pending = True
            QTimer.singleShot(0, self, self._fit_sidebar_now)

    def _fit_sidebar_now(self) -> None:
        """Make the sidebar this panel scrolls in wide enough for it and its scroll bar (#946).

        The scroll area took the panel's width without the vertical scroll bar's,
        so a long panel always scrolled sideways by that bar's width, more so at a
        larger text size, and a panel that grew with the text kept overflowing.

        The floor is now what the panel *needs*, not what it prefers (#1088): a row
        shortens the name in its column rather than widening the whole sidebar, so the
        sidebar keeps the width the reader saved instead of being pushed out by the
        longest label of the longest translation. The sideways scroll bar is allowed to
        appear rather than switched off: a panel that still does not fit says so by
        scrolling, where hiding the bar shows the reader a cut-off criterion and no clue
        that anything was missing.
        """
        self._sidebar_fit_pending = False
        viewport = QWidget.parentWidget(self)
        scroll = QWidget.parentWidget(viewport) if viewport is not None else None
        if not isinstance(scroll, QScrollArea) or scroll.widget() is not self:
            return
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._fit_rows()
        # Ours to move down again at a smaller size; a minimum a page set itself is kept.
        ours = scroll.property("fpdb_fitted_min_width")
        width = self.minimumSizeHint().width() + scroll.verticalScrollBar().sizeHint().width() + 2 * scroll.frameWidth()
        if scroll.minimumWidth() in (0, ours) or scroll.minimumWidth() < width:
            scroll.setMinimumWidth(width)
            scroll.setProperty("fpdb_fitted_min_width", width)

    def __init__(self, db: Any, display: dict[str, Any] | None = None) -> None:
        """Initialize the Filters widget.

        Args:
            db: Database connection object
            display: Dictionary controlling which filter sections to display
        """
        if display is None:
            display = {}
        super().__init__(None)
        self.db = db
        self.db_cursor: Any = db.connection.cursor() if getattr(db, "connection", None) else db.cursor
        self.sql = db.sql
        self.conf = db.config
        self.display = display
        self.heroList: Any = None
        self.cbSites: dict[str, QCheckBox] = {}
        self.cbGames: dict[str, QCheckBox] = {}
        self.cbLimits: dict[str, QCheckBox] = {}
        self.cbPositions: dict[str, QCheckBox] = {}
        self.cbCurrencies: dict[str, QCheckBox] = {}
        self.cbGraphops: dict[str, Any] = {}
        self.cbTourney: dict[str, QCheckBox] = {}
        self.cbTourneyCat: dict[str, QCheckBox] = {}
        self.cbTourneyLim: dict[str, QCheckBox] = {}
        self.tourneyFormat: QComboBox | None = None  # knockout or freezeout (#447)
        self.cbTourneyBuyin: dict[str, QCheckBox] = {}
        self.mirrors: list[CheckboxMirror] = []  # searchable views over the boxes above (#951)

        self.gameName = {
            "27_1draw": _("Single Draw 2-7 Lowball"),
            "27_3draw": _("Triple Draw 2-7 Lowball"),
            "a5_3draw": _("Triple Draw A-5 Lowball"),
            "5_studhi": _("5 Card Stud"),
            "badugi": _("Badugi"),
            "badacey": _("Badacey"),
            "badeucey": _("Badeucey"),
            "drawmaha": _("2-7 Drawmaha"),
            "a5_1draw": _("A-5 Single Draw"),
            "27_razz": _("2-7 Razz"),
            "fivedraw": _("5 Card Draw"),
            "holdem": _("Hold'em"),
            "6_holdem": _("Hold'em"),
            "omahahi": _("Omaha"),
            "aof_omaha": _("AoF Omaha"),
            "aof_holdem": _("AoF Hold'em"),
            "fusion": _("Fusion"),
            "omahahilo": _("Omaha Hi/Lo"),
            "razz": _("Razz"),
            "studhi": _("7 Card Stud"),
            "studhilo": _("7 Card Stud Hi/Lo"),
            "5_omahahi": _("5 Card Omaha"),
            "5_omaha8": _("5 Card Omaha Hi/Lo"),
            "cour_hi": _("Courchevel"),
            "cour_hilo": _("Courchevel Hi/Lo"),
            "2_holdem": _("Double hold'em"),
            "irish": _("Irish"),
            "6_omahahi": _("6 Card Omaha"),
        }

        self.currencyName = {
            "USD": _("US Dollar"),
            "EUR": _("Euro"),
            "T$": _("Tournament Dollar"),
            "play": _("Play Money"),
        }

        self.filterText = {
            "limitsall": _("All"),
            "limitsnone": _("None"),
            "limitsshow": _("Show Limits"),
            "gamesall": _("All"),
            "gamesnone": _("None"),
            "positionsall": _("All"),
            "positionsnone": _("None"),
            "currenciesall": _("All"),
            "currenciesnone": _("None"),
            "seatsbetween": _("Between:"),
            "seatsand": _("And:"),
            "seatsshow": _("Show Number of Players"),
            "playerstitle": _("Hero:"),
            "sitestitle": (_("Sites") + ":"),
            "gamestitle": (_("Games") + ":"),
            "tourneytitle": (_("Tourney") + ":"),
            "tourneycat": (_("Category") + ":"),
            "tourneyformat": (_("Format") + ":"),
            "limitstitle": _("Limits:"),
            "positionstitle": _("Positions:"),
            "seatstitle": _("Number of Players:"),
            "tourneylim": (_("Limit Type") + ":"),
            "groupstitle": _("Grouping:"),
            "posnshow": _("Show Position Stats"),
            "tourneybuyin": (_("Buyin") + ":"),
            "datestitle": _("Date:"),
            "currenciestitle": (_("Currencies") + ":"),
            "groupsall": _("All Players"),
            "cardstitle": (_("Hole Cards") + ":"),
            "limitsFL": "FL",
            "limitsNL": "NL",
            "limitsPL": "PL",
            "limitsCN": "CAP",
            "limitsCP": "CAP PL",
            "limitsAL": "AoF",
            "ring": _("Ring"),
            "tour": _("Tourney"),
            "limitsHP": "HP",
        }

        gen = self.conf.get_general_params()
        self.day_start = 0.0

        if "day_start" in gen:
            self.day_start = float(gen["day_start"])

        root_layout = QVBoxLayout()
        self.setLayout(root_layout)
        self._footer_layout: QVBoxLayout | None = None  # set by build_sidebar: Apply stays outside the scroll
        self._footer: QWidget | None = None
        self._button_frame: QWidget | None = None
        self._rows: list[LabeledRow] = []  # one criterion per row, in reading order (#1088)
        self._more: CollapsibleGroup | None = None  # the criteria kept behind one toggle (#1088)
        self._more_open = False  # a rebuild keeps the reader's choice
        self._apply_density_metrics()

        self.callback: dict[str, Any] = {}
        self.missing_values = {}

        # Style is managed by qt_material applied at application level
        # We only add specific adjustments if necessary
        self.setStyleSheet(self.get_filter_specific_styles())
        self.make_filter()

    def _apply_density_metrics(self) -> None:
        """Section spacing and margins of the saved density (#951)."""
        from fpdb_3_legacy.ThemeManager import ThemeManager

        metrics = metrics_for(ThemeManager().get_filter_density())
        self._metrics = metrics
        layout = self.layout()
        if layout is not None:
            layout.setContentsMargins(metrics.margin, metrics.margin // 2, metrics.margin, metrics.margin // 2)
            layout.setSpacing(metrics.spacing)
        if self._more is not None:
            self._more.set_spacing(metrics.spacing)
        self._fit_rows()

    def _fit_rows(self) -> None:
        """Give every labeled row the same label column (#1088).

        One column for all of them is what makes a stack of rows read as a table instead of
        a ragged list. It is as wide as the longest name drawn at the size the reader chose,
        and no wider than twice the density's column, so a language with much longer words
        shortens a name (with its full text in the tooltip) rather than squeezing the
        controls of the whole sidebar into nothing.
        """
        metrics = getattr(self, "_metrics", metrics_for(None))
        needed = max((row.label_hint_width() for row in self._rows), default=0)
        column = max(metrics.label_width, min(needed, 2 * metrics.label_width))
        for row in self._rows:
            row.set_label_width(column)

    def apply_density(self) -> None:
        """Re-style the sidebar for the density just chosen (View > Filter density)."""
        stylesheet = self.get_filter_specific_styles()
        self.setStyleSheet(stylesheet)
        if self._footer is not None:
            self._footer.setStyleSheet(stylesheet)
        self._apply_density_metrics()
        self._name_actions()
        self._fit_sidebar()

    def build_sidebar(self, content: QWidget | None = None) -> QWidget:
        """The sidebar a report shows: the filters scroll, Apply and Reset stay in view (#951).

        The buttons move out of the scrolling panel into a footer under it, so
        a long list of filters never pushes Apply off screen.
        """
        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setObjectName("filterSidebar")
        scroll.setWidget(content or self)  # a report may wrap the filters with its own panels
        scroll.setWidgetResizable(True)
        footer = QWidget()
        footer.setObjectName("filterSidebar")  # the buttons' styling hangs on this name
        footer.setStyleSheet(self.get_filter_specific_styles())
        self._footer = footer
        self._footer_layout = QVBoxLayout(footer)
        self._footer_layout.setContentsMargins(6, 6, 6, 6)
        frame = self._button_frame
        if frame is not None:
            lay = self.layout()
            if lay is not None:
                lay.removeWidget(frame)
            self._footer_layout.addWidget(frame)
        outer.addWidget(scroll, 1)
        outer.addWidget(footer)
        getter = getattr(self.conf, "get_table_layout", None)
        setter = getattr(self.conf, "set_table_layout", None)
        self.sidebar_collapse = SidebarCollapse(
            container,
            (lambda: getter("filter_sidebar")) if getter else None,  # one layout, shared by every report
            (lambda value: setter("filter_sidebar", value)) if setter else None,
        )
        return container

    def get_filter_specific_styles(self) -> str:
        """Specific styles for filters that complement the qt_material theme."""
        try:
            from fpdb_3_legacy.ThemeManager import ThemeManager

            return ThemeManager().build_filter_stylesheet()
        except Exception:
            log.exception("Unable to build theme-aware filter stylesheet")
            return ""

    def make_filter(self) -> None:  # noqa: PLR0912, C901, PLR0915
        """Create all filter widgets based on display configuration.

        This method is complex by design as it handles multiple filter types
        and their conditional display logic.
        """
        t0 = time.perf_counter()
        self.mirrors = []
        self.siteid: dict[str, int] = {}
        self.cards: dict[str, bool] = {}
        self.type: str | None = None

        for site in self.conf.get_supported_sites():
            self.db_cursor.execute(self.sql.query["getSiteId"], (site,))
            result = self.db_cursor.fetchall()
            if len(result) == 1:
                self.siteid[site] = result[0][0]
            else:
                log.debug("Either 0 or more than one site matched for %s", site)
        # PHH hands come from a data source, not a configured room: offered when stored.
        self.phh_players = self._phh_players()
        if self.phh_players:
            self.siteid[PHH_SITE_NAME] = PHH_SITE_ID

        self.start_date = QDateEdit(QDate(1970, 1, 1))
        self.end_date = QDateEdit(QDate(2100, 1, 1))

        self.cbGroups: dict[str, QCheckBox] = {}
        self.phands: Any = None
        layout = cast("QBoxLayout", self.layout())  # __init__ gives the panel a vertical box
        self._rows = []
        self._more = None

        if self.display.get("Presets", False) and (presets := self.create_presets_frame()) is not None:
            layout.addWidget(self._labeled_row(_("Preset") + ":", presets, _("Named sets of filters")))
        if self.display.get("Heroes", False):
            layout.addWidget(self.create_player_frame())
        if self.display.get("Sites", False):
            layout.addWidget(self.create_sites_frame())
        if self.display.get("Games", False):
            layout.addWidget(self.create_games_frame())
        if self.display.get("TourneyBuyin", False):
            layout.addWidget(self.create_tourney_buyin_frame())
        if self.display.get("Limits", False):
            layout.addWidget(self.create_limits_frame())
        if self.display.get("Currencies", False):
            layout.addWidget(self.create_currencies_frame())
        if self.display.get("Dates", False):
            layout.addWidget(self.create_date_frame())
        # Everything below shapes the next load but is not needed to read a report, so it
        # waits behind one toggle (#1088): a criterion kept there still shows as a chip
        # above the results once it is applied.
        for shown, make in (
            ("Tourney", self.create_tourney_frame),
            ("TourneyCat", self.create_tourney_cat_frame),
            ("TourneyLim", self.create_tourney_lim_frame),
            ("TourneyFormat", self.create_tourney_format_frame),
            ("Positions", self.create_positions_frame),
            ("Seats", self.create_seats_frame),
            ("Groups", self.create_groups_frame),
            ("Cards", self.create_cards_frame),
            ("GraphOps", self.create_graph_ops_frame),
        ):
            if self.display.get(shown, False):
                self._fold(make())
        if self._more is not None:
            layout.addWidget(self._more)
        layout.addStretch(1)  # the rows keep their height; the spare room stays at the bottom
        if self.display.get("Button1", False) or self.display.get("Button2", False):
            self._button_frame = self.create_buttons()
            (self._footer_layout or layout).addWidget(self._button_frame)

        self._fit_rows()
        self.set_default_hero()
        # The shipped presets are offered where the values this report offers allow them,
        # and those are only known once the frames are filled *and* the hero cascade has
        # run: a hero who plays no Omaha leaves Pot Limit Omaha with nothing to select, so
        # offering it would apply an empty report. Reloading adds nothing to the settings
        # file: the list is read from the catalogue (#1090).
        self._reload_presets()
        self.end_read_transaction()
        log.info("[PERF-TIMING] Filters.make_filter built in %.3f s", time.perf_counter() - t0)

    def _labeled_row(self, title: str, content: QWidget, tooltip: str = "") -> LabeledRow:
        """Put a criterion's name beside its controls, on one row of the sidebar (#1088)."""
        metrics = getattr(self, "_metrics", metrics_for(None))
        row = LabeledRow(title, content, label_width=metrics.label_width, spacing=metrics.spacing)
        if tooltip:
            row.setToolTip(tooltip)
        self._rows.append(row)
        return row

    def _fold(self, content: QWidget) -> None:
        """Move a criterion into the folded group, creating it on the first one (#1088)."""
        if self._more is None:
            metrics = getattr(self, "_metrics", metrics_for(None))
            self._more = CollapsibleGroup(_("Advanced options"), spacing=metrics.spacing)
            self._more.set_open(self._more_open)
            self._more.openChanged.connect(self._remember_more)
        self._more.add(content)

    def _remember_more(self, open_: bool) -> None:
        self._more_open = open_

    def add_extra_row(self, widget: QWidget) -> None:
        """Add a report's own control as the last everyday row, above the folded group (#1088)."""
        layout = self.layout()
        if not isinstance(layout, QBoxLayout):
            return
        if self._more is None:
            layout.addWidget(widget)
            return
        layout.insertWidget(layout.indexOf(self._more), widget)

    def _clear_layout(self, layout: Any) -> None:
        """Recursively remove and delete every item from a layout."""
        if layout is None:
            return
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            else:
                self._clear_layout(item.layout())

    def rebuild(self) -> None:
        """Rebuild every filter widget from the current database state, keeping the selection.

        Called after an import so newly imported games, limits, currencies and
        tournament types appear without reopening the stats tab. Each tab builds
        its Filters panel only once (at creation), so without this the panel keeps
        showing the pre-import database state. Button names/callbacks installed by
        the parent tab are preserved.

        Recreating the controls used to reset the hero, the period and every selection
        with them, which silently widened an open report to everybody's hands (#1087).
        The selection is captured before the rebuild and fitted to the new options
        afterwards, by stable id: All follows the values that now exist, None stays
        empty, a subset that lost a value shrinks to the values that remain and never
        widens to All, and the hero and the period are put back as they were.
        """
        saved = self._capture_selection()
        saved_callbacks = dict(self.callback)
        button1_text = self.Button1.text() if getattr(self, "Button1", None) else None
        button2_text = self.Button2.text() if getattr(self, "Button2", None) else None

        self._clear_layout(self.layout())
        if self._footer_layout is not None and self._button_frame is not None:
            self._footer_layout.removeWidget(self._button_frame)
            self._button_frame.setParent(None)
            self._button_frame.deleteLater()
        self._button_frame = None

        self.heroList = None
        self.tourneyFormat = None
        for name in (
            "cbSites",
            "cbGames",
            "cbLimits",
            "cbPositions",
            "cbCurrencies",
            "cbGraphops",
            "cbTourney",
            "cbTourneyCat",
            "cbTourneyLim",
            "cbTourneyBuyin",
            "cbGroups",
        ):
            setattr(self, name, {})
        self.callback = {}

        self.make_filter()

        # Restore the wiring the parent tab installed after construction.
        if button1_text is not None and getattr(self, "Button1", None):
            self.Button1.setText(button1_text)
        if button2_text is not None and getattr(self, "Button2", None):
            self.Button2.setText(button2_text)
        if "button1" in saved_callbacks and getattr(self, "Button1", None):
            self.registerButton1Callback(saved_callbacks["button1"])
        if "button2" in saved_callbacks and getattr(self, "Button2", None):
            self.registerButton2Callback(saved_callbacks["button2"])
        if "cards" in saved_callbacks:
            self.callback["cards"] = saved_callbacks["cards"]
        self._restore_selection(saved)
        if self.missing_values:
            self.appliedChanged.emit()  # the bar says what the database no longer offers
        self._connect_pending()
        self.controlsRebuilt.emit()
        if self._pending_refresh is not None:
            self._pending_refresh.start()  # the controls are back: look at them again

    def _capture_selection(self) -> tuple[Any, FilterState]:
        """What survives a rebuild: the hero, identified by its item data, and the criteria."""
        hero = self.heroList.currentData() if self.heroList is not None else None
        return hero, self.capture_state()

    def _restore_selection(self, saved: tuple[Any, FilterState]) -> None:
        """Put the captured hero and criteria back on the rebuilt controls (#1087).

        The hero goes first: its cascade offers only what that hero played, and the saved
        criteria are then fitted to what it leaves. A value the database no longer offers
        is reported in :attr:`missing_values` rather than dropped in silence.
        """
        hero, state = saved
        self.missing_values = self._restore_hero(hero)
        for criterion, _title, boxes, through_row in self._chip_groups():
            value = state.get(criterion)
            if not boxes or not isinstance(value, Selection) or value.mode is Mode.ALL:
                continue  # the default: whatever the rebuilt controls offer stands
            lost = tuple(offered for offered in value.values if offered not in boxes)
            if lost:
                self.missing_values[criterion] = lost
            for key in self._offered_boxes(boxes, through_row=through_row):
                boxes[key].setChecked(value.contains(key))
        if isinstance(seats := state.get("seats"), RangeValue):
            spins = getattr(self, "sbSeats", {})
            if "from" in spins and "to" in spins:
                spins["from"].setValue(spins["from"].minimum() if seats.low is None else seats.low)
                spins["to"].setValue(spins["to"].maximum() if seats.high is None else seats.high)
        if isinstance(period := state.get("period"), PeriodValue) and getattr(self, "date_preset", None) is not None:
            self._apply_period(period)
        fmt = state.get("tourney_format")
        if fmt is not None and self.tourneyFormat is not None:
            self.tourneyFormat.setCurrentIndex(max(self.tourneyFormat.findData(fmt), 0))

    def _restore_hero(self, hero: Any) -> dict[str, tuple[str, ...]]:
        """Select the hero the sidebar had before the rebuild; say so when it is gone."""
        if hero is None or self.heroList is None:
            return {}
        for index in range(self.heroList.count()):
            if self.heroList.itemData(index) == hero:
                self.heroList.setCurrentIndex(index)  # its cascade offers what this hero played
                return {}
        log.info("The hero selected before the rebuild is no longer offered: %s", hero)
        return {"hero": (str(hero),)}

    def set_default_hero(self) -> None:
        """Set the default hero selection to the first available hero."""
        if self.heroList and self.heroList.count() > 0:
            self.heroList.setCurrentIndex(0)
            self.update_filters_for_hero()

    def _create_card_container(self, title: str, fill_func: Any, tooltip: str = "", *args, **kwargs) -> QWidget:
        """One criterion as a labeled row: its name, then the card that holds its controls (#1088).

        The card is still a titleless ``QGroupBox`` -- flat, with the divider the theme gives
        it -- and the name moved out of a heading band of its own into the row's label
        column, which is what turns two bands per criterion into one.
        """
        card_box = QGroupBox()
        if tooltip:
            card_box.setToolTip(tooltip)

        # Call the fill function to add contents to the card
        fill_func(card_box, *args, **kwargs)

        card_layout = card_box.layout()
        if card_layout is not None:
            # The card no longer stands under a heading of its own, so its inner margins have
            # nothing to separate it from: they only put the first control below the name
            # beside it, which is what made a labeled row read as two stacked bands (#1088).
            # QGroupBox reserves a style-dependent top inset even without a title.
            # Keep the layout's minimum height consistent with that inset so a
            # 40 px combo never extends below the card's frame by a few pixels.
            card_layout.setContentsMargins(0, 0, 0, 4)

        return self._labeled_row(title, card_box, tooltip)

    def create_player_frame(self) -> QWidget:
        """Create the player selection frame."""
        self.leHeroes: dict[str, QLineEdit] = {}
        return self._create_card_container(
            self.filterText["playerstitle"],
            self.fillPlayerFrame,
            "Select the poker player (hero) to analyze",
            self.display,
        )

    def create_sites_frame(self) -> QWidget:
        """Create the sites selection frame."""
        self.cbSites = {}
        return self._create_card_container(
            self.filterText["sitestitle"],
            self.fillSitesFrame,
            "Filter by poker sites (PokerStars, Winamax, etc.)",
        )

    def create_games_frame(self) -> QWidget:
        """Create the games selection frame."""
        return self._create_card_container(
            self.filterText["gamestitle"],
            self.fillGamesFrame,
            "Filter by poker game variants (Hold'em, Omaha, Stud, etc.)",
        )

    def create_tourney_frame(self) -> QWidget:
        """Create the tournament type selection frame."""
        self.cbTourney = {}
        return self._create_card_container(
            self.filterText["tourneytitle"],
            self.fillTourneyTypesFrame,
            "Filter by tournament type (Ring games vs Tournaments)",
        )

    def create_tourney_cat_frame(self) -> QWidget:
        """Create the tournament category selection frame."""
        self.cbTourneyCat = {}
        return self._create_card_container(self.filterText["tourneycat"], self.fillTourneyCatFrame)

    def create_tourney_format_frame(self) -> QWidget:
        """Create the knockout / freezeout selection frame (#447)."""
        return self._create_card_container(self.filterText["tourneyformat"], self.fillTourneyFormatFrame)

    def fillTourneyFormatFrame(self, frame: QGroupBox) -> None:
        """Fill the tournament format frame: every tournament, knockouts only or freezeouts only."""
        from fpdb_3_legacy.tourney_format import FORMAT_ALL, FORMAT_FREEZEOUT, FORMAT_KNOCKOUT

        vbox = QVBoxLayout()
        frame.setLayout(vbox)
        self.tourneyFormat = QComboBox()
        self.tourneyFormat.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.tourneyFormat.setMinimumContentsLength(8)
        self.tourneyFormat.addItem(_("All tournaments"), FORMAT_ALL)
        self.tourneyFormat.addItem(_("Knockouts only"), FORMAT_KNOCKOUT)
        self.tourneyFormat.addItem(_("Freezeouts only"), FORMAT_FREEZEOUT)
        vbox.addWidget(self.tourneyFormat)

    def getTourneyFormat(self) -> str:
        """The selected tournament format: ``all``, ``knockout`` or ``freezeout``."""
        # Read through ``getattr``: the Format card's tests drive a host reduced to the two
        # methods they exercise, with none of the sidebar's request bookkeeping.
        query = getattr(self, "_query_request", None)
        request = query() if callable(query) else None
        if request is not None:
            return str(request.state.get("tourney_format") or "all")
        if self.tourneyFormat is None:
            return "all"
        return str(self.tourneyFormat.currentData() or "all")

    def create_tourney_lim_frame(self) -> QWidget:
        """Create the tournament limit selection frame."""
        self.cbTourneyLim = {}
        return self._create_card_container(self.filterText["tourneylim"], self.fillTourneyLimFrame)

    def create_tourney_buyin_frame(self) -> QWidget:
        """Create the tournament buyin selection frame."""
        self.cbTourneyBuyin = {}
        return self._create_card_container(self.filterText["tourneybuyin"], self.fillTourneyBuyinFrame)

    def create_currencies_frame(self) -> QWidget:
        """Create the currencies selection frame."""
        return self._create_card_container(
            self.filterText["currenciestitle"],
            self.fillCurrenciesFrame,
            "Filter by currency (USD, EUR, Play Money, etc.)",
        )

    def create_limits_frame(self) -> QWidget:
        """Create the limits selection frame."""
        return self._create_card_container(
            self.filterText["limitstitle"],
            self.fillLimitsFrame,
            "Filter by betting limits and stake levels",
            self.display,
        )

    def create_positions_frame(self) -> QWidget:
        """Create the positions selection frame."""
        return self._create_card_container(
            self.filterText["positionstitle"],
            self.fillPositionsFrame,
            "Filter by table positions (Button, Small Blind, Big Blind, etc.)",
            self.display,
        )

    def create_graph_ops_frame(self) -> QWidget:
        """Create the graph options frame."""
        self.cbGraphops = {}
        return self._create_card_container(_("Graphing Options") + ":", self.fillGraphOpsFrame)

    def create_seats_frame(self) -> QWidget:
        """Create the seats selection frame."""
        self.sbSeats: dict[str, QSpinBox] = {}
        return self._create_card_container(self.filterText["seatstitle"], self.fillSeatsFrame)

    def create_groups_frame(self) -> QWidget:
        """Create the groups selection frame."""
        return self._create_card_container(self.filterText["groupstitle"], self.fillGroupsFrame, "", self.display)

    def create_date_frame(self) -> QWidget:
        """Create the date range selection frame."""
        return self._create_card_container(
            self.filterText["datestitle"], self.fillDateFrame, "Filter by date range for your poker sessions"
        )

    def create_cards_frame(self) -> QWidget:
        """Create the hole cards selection frame."""
        return self._create_card_container(
            self.filterText["cardstitle"],
            self.fillHoleCardsFrame,
            "Filter by starting hole cards (AA, AK, etc.)",
        )

    def create_buttons(self) -> QWidget:
        """Create action buttons widget: the report's action, and a compact Reset beside it.

        The report's buttons used to be stacked, one under the other, each painted as the
        primary action, which pushed a 178px wall of blue under the filters and left the
        reader unsure which of them loaded anything (#1088). They share one row now, and
        :meth:`_name_actions` keeps exactly one of them primary: the one whose callback
        runs the query. Reset never loads anything, so it is the secondary one.
        """
        button_frame = ResponsiveButtons()
        if self.display.get("Button1", False):
            self.Button1 = WrappingButton("Unnamed 1")  # pylint: disable=invalid-name  # legacy public API
            button_frame.add_button(self.Button1, 1)
        if self.display.get("Button2", False):
            self.Button2 = WrappingButton("Unnamed 2")  # pylint: disable=invalid-name  # legacy public API
            button_frame.add_button(self.Button2, 1)
        self.reset_button = WrappingButton(_("Reset filters"))
        self.reset_button.setObjectName("filterReset")  # secondary: Apply is the primary action
        self.reset_button.setToolTip(_("Back to every value; nothing is loaded until you apply."))
        self.reset_button.clicked.connect(self.reset_filters)
        button_frame.add_button(self.reset_button)
        self._name_actions()
        return button_frame

    def _name_actions(self) -> None:
        """Give the button that loads the report the primary look, the others the secondary (#1088).

        The report's name and callback are registered after the sidebar is built, so the
        decision cannot be made in :meth:`create_buttons` alone: :meth:`create_active_bar`
        calls this again once the report has said which button runs its query.
        """
        for index in (1, 2):
            button = getattr(self, f"Button{index}", None)
            if button is None:
                continue
            primary = self.apply_button == index
            name = "filterPrimary" if primary else "filterSecondary"
            if button.objectName() != name:
                button.setObjectName(name)
                button.style().unpolish(button)  # the stylesheet keys off the object name
                button.style().polish(button)

    # -- applied-population summary: chips above the results (#951) --------

    def _chip_groups(self) -> list[tuple[str, str, dict[str, QCheckBox], bool]]:
        """``(criterion id, title, boxes, offered-through-its-row)`` for each multi-value filter."""
        return [
            ("sites", _("Sites"), self.cbSites, True),
            ("games", _("Games"), self.cbGames, False),
            ("stakes", _("Stakes"), self.cbLimits, False),
            ("currencies", _("Currency"), self.cbCurrencies, False),
            ("buyin", _("Buy-in"), self.cbTourneyBuyin, False),
            ("positions", _("Positions"), self.cbPositions, False),
            ("tourney_type", _("Type"), self.cbTourney, False),
            ("tourney_category", _("Category"), self.cbTourneyCat, False),
            ("tourney_limit", _("Limit type"), self.cbTourneyLim, False),
        ]

    def _offered_boxes(self, boxes: dict[str, QCheckBox], *, through_row: bool) -> list[str]:
        """The values a filter offers: enabled, and not hidden by the hero cascade."""
        for mirror in self.mirrors:
            if mirror.boxes is boxes:
                return mirror.offered()
        offered = []
        for key, box in boxes.items():
            row = box.parentWidget() if through_row else None
            if box.isEnabled() and not box.isHidden() and not (row is not None and row.isHidden()):
                offered.append(key)
        return offered

    def describe_population(self, state: FilterState | None = None, hero: str | None = None) -> list[Chip]:
        """Chips for the population ``state`` describes, or for the control values now.

        A criterion left at its default has no chip. Reading a state is what lets a load
        freeze its chips when it starts and publish them when its results land: the boxes
        may describe another edit by then (#1087). ``hero`` overrides the selected hero,
        for the same reason -- the population on screen belongs to the hero it was read
        with, not to the one the combo shows now.
        """
        state = self.capture_state() if state is None else state
        chips: list[Chip] = []
        selected_hero = self._current_hero() if hero is None else hero
        if selected_hero:
            chips.append(Chip("hero", selected_hero, removable=False))
        for criterion, title, boxes, through_row in self._chip_groups():
            keys = self._offered_boxes(boxes, through_row=through_row)
            selection = state.get(criterion, Selection.all())
            chip = selection_chip(
                criterion,
                title,
                [(key, boxes[key].text()) for key in keys],
                {key for key in keys if selection.contains(key)},
            )
            if chip is not None:
                chips.append(chip)
        chips.extend(chip for chip in self._single_criteria_chips(state) if chip is not None)
        return chips

    def _single_criteria_chips(self, state: FilterState) -> list[Chip]:
        """The one-value chips of ``state``: tournament format, seat range and period."""
        chips: list[Chip] = []
        if (format_chip := self._format_chip(state)) is not None:
            chips.append(format_chip)
        seats = state.get("seats")
        spins = getattr(self, "sbSeats", {})
        if isinstance(seats, RangeValue) and seats.low is not None and seats.high is not None:
            if "from" in spins and "to" in spins:
                chip = range_chip(
                    "seats",
                    _("Players"),
                    seats.low,
                    seats.high,
                    (spins["from"].minimum(), spins["to"].maximum()),
                )
                if chip is not None:
                    chips.append(chip)
        period = state.get("period")
        if isinstance(period, PeriodValue) and getattr(self, "date_preset", None) is not None:
            custom = f"{period.start} → {period.end}" if period.preset == dp.CUSTOM else None
            chip = period_chip(
                self._period_label(period.preset), is_default=period.preset == dp.ALL_HISTORY, custom_range=custom
            )
            if chip is not None:
                chips.append(chip)
        return chips

    def _format_chip(self, state: FilterState) -> Chip | None:
        """The tournament-format chip of ``state``; none for "all tournaments"."""
        fmt = state.get("tourney_format")
        selector = self.tourneyFormat
        if fmt is None or selector is None:
            return None
        index = selector.findData(fmt)
        label = selector.itemText(index) if index >= 0 else str(fmt)
        return Chip("tourney_format", _("Format: {value}").format(value=label))

    def _period_label(self, preset: str) -> str:
        """The label of a date preset in this sidebar, or the preset id when it offers none."""
        selector = getattr(self, "date_preset", None)
        if selector is None:
            return preset
        index = selector.findData(preset)
        return selector.itemText(index) if index >= 0 else preset

    @property
    def controller(self) -> FilterController:
        """The draft, requested and displayed state of this sidebar (#951, #1087).

        The widgets stay the source of the edits: this only records what they asked for
        and what came back, so a load that failed or is still running cannot pass for the
        population on screen.
        """
        if self._controller is None:
            self._controller = FilterController(capabilities_from_display("filters", self.display))
        return self._controller

    def _sync_draft(self) -> None:
        self.controller.replace_draft(self.capture_state())

    def _current_hero(self) -> str:
        hero = self.heroList
        return hero.currentText() if hero is not None and hero.count() > 0 else ""

    def _current_hero_data(self) -> Any:
        """The hero item's data: which profile, room alias or player the combo stands for."""
        hero = self.heroList
        return hero.currentData() if hero is not None and hero.count() > 0 else None

    def _begin_load(self) -> ApplyRequest:
        """Freeze the one request this load queries (#1087).

        The draft becomes the request together with the hero it resolved and the date
        window it reads, so the query a report runs a moment later cannot pick up an edit
        made in between, nor a poker day that turned meanwhile. The chips that describe
        this population are frozen with it, because by the time the results land the
        widgets may describe something else.

        A prepared population -- one a chip removal read off the screen -- brings its own
        hero and window: the load queries that population, and the widgets keep whatever
        unrelated edits they hold.
        """
        prepared = self._prepared
        self._prepared = None
        window: tuple[str, str] | None
        if prepared is None:
            self._sync_draft()
            state, hero, hero_data = self.controller.draft, self._current_hero(), self._current_hero_data()
            window = _query_window(self)
        else:
            state, hero, hero_data = prepared
            window = self._state_window(state)
        request = self.controller.apply(state=state, hero=hero, window=window, hero_data=hero_data)
        self.last_request = request
        self._load_chips = (request.generation, tuple(self.describe_population(state, hero)))
        return request

    def _state_window(self, state: FilterState) -> tuple[str, str] | None:
        """The date window the population ``state`` covers, its relative preset read now.

        ``None`` when the state carries no period. A chip removed from the population on
        screen reloads that population (#1087), so an unapplied edit to the dates must not
        move the window the load reads -- the dates on screen are the ones it queries.
        """
        period = state.get("period")
        if not isinstance(period, PeriodValue):
            return None
        if period.preset == dp.CUSTOM and period.start and period.end:
            return _window_bounds(self.day_start, date.fromisoformat(period.start), date.fromisoformat(period.end))
        bounds = dp.preset_range(period.preset, self._now(), self.day_start)
        return None if bounds is None else _window_bounds(self.day_start, *bounds)

    def _query_request(self) -> ApplyRequest | None:
        """The request a load in flight queries, when the widgets may describe another edit.

        A report builds its query from the sidebar while its load runs. The population that
        load queries is the request's, not the draft's: removing a chip from the results on
        screen reloads those results, and an edit the user has not applied must not slip
        into the query on the way (#1087).
        """
        request = getattr(self, "last_request", None)
        if request is None:
            return None
        return request if self.controller.status is LoadStatus.LOADING else None

    def _population_values(
        self, criterion: str, boxes: dict[str, QCheckBox], *, through_row: bool = False
    ) -> list[str] | None:
        """What ``criterion`` selects in the population a load queries, or ``None`` for the widgets."""
        request = self._query_request()
        selection = request.state.get(criterion) if request is not None else None
        if not isinstance(selection, Selection):
            return None
        return list(selection.resolve(self._offered_boxes(boxes, through_row=through_row)))

    def is_current_request(self, request: ApplyRequest) -> bool:
        """False once a newer apply has happened: a slow response must not overwrite newer results."""
        return self.controller.is_current(request)

    def mark_applied(self) -> ApplyRequest:
        """The request of the load starting now; one generation per logical load.

        A report loading from its own button calls this at entry: the button wrapper has
        already frozen the population, so freezing it again would give one click two
        generations and leave the report holding the wrong one. An automatic load (#943),
        a drill-down or a rebuild starts a request here instead.
        """
        if self._in_callback is not None:
            return self._in_callback
        return self._begin_load()

    def mark_displayed(self, request: ApplyRequest) -> bool:
        """``request``'s results -- rows, a plot, or an empty result -- are what the report shows.

        The chips follow this, not the last click: a load that failed or is still running
        must not describe a population nobody is looking at. An empty result is a result,
        so it takes over the chips too; a failure is not, and goes to :meth:`mark_failed`.
        """
        if not self.controller.mark_displayed(request):
            return False
        frozen = self._load_chips
        self._applied_chips = frozen[1] if frozen is not None and frozen[0] == request.generation else ()
        self.appliedChanged.emit()
        return True

    def mark_failed(self, request: ApplyRequest, reason: str = "") -> bool:
        """``request`` produced no result: the previous view and its chips stand, and say why.

        A report that tore its results down for the failed load clears the chips with
        :meth:`clear_applied` instead: they must never describe an empty screen nobody
        asked for.
        """
        if not self.controller.mark_failed(request, reason):
            return False
        self.appliedChanged.emit()
        return True

    def mark_cancelled(self, request: ApplyRequest, reason: str = "") -> bool:
        """``request`` was abandoned before answering: nothing was shown, nothing changes."""
        if not self.controller.mark_cancelled(request, reason):
            return False
        self.appliedChanged.emit()
        return True

    def clear_applied(self) -> None:
        """Forget the applied population: what is shown no longer comes from these filters.

        A report showing a selection another tab sent (a session, a calendar day) is not
        the result of the sidebar, so it must not keep the chips of an earlier load.
        """
        self._applied_chips = None
        self.controller.clear_displayed()
        self.appliedChanged.emit()

    def applied_chips(self) -> tuple[Chip, ...]:
        """Chips of the population the report shows; empty before a load succeeds."""
        return self._applied_chips or ()

    def status_text(self) -> str:
        """What the bar says about a load that produced no result; empty otherwise (#1087)."""
        status = self.controller.status
        if status is LoadStatus.FAILED:
            return _("The last load failed.")
        if status is LoadStatus.CANCELLED:
            return _("The last load was cancelled.")
        if self.missing_values:
            return _("Some filter values are no longer available.")
        return ""

    def has_pending_changes(self) -> bool:
        """True when the filters ask for something the results on screen do not show.

        Compared with the displayed population, not with the last click: a load that is
        still running, or one that failed, leaves the reader looking at the previous
        results, and an edit they have made is not in them (#1087).
        """
        if self._applied_chips is None:  # nothing from this sidebar is on screen
            return False
        self._sync_draft()
        displayed = self.controller.displayed
        if displayed is None:
            return False
        if self._current_hero() != displayed.hero:
            return True
        return self.controller.differs_from_displayed(self.controller.draft, self.controller.scope)

    def pending_criteria(self) -> tuple[str, ...]:
        """Which criteria the sidebar holds that the results on screen do not (#1089).

        ``has_pending_changes`` says whether anything is waiting; this says what, so
        the bar above the results can name it. It matters most with the sidebar
        collapsed, where that line is the only thing left that describes the filters.
        """
        if not self.has_pending_changes():
            return ()
        return tuple(
            criterion_title(criterion)
            for criterion in self.controller.differing_criteria(self.controller.draft, self.controller.scope)
        )

    def _reset_criterion(self, criterion: str) -> None:
        """Put one criterion back to its default, as an unapplied edit."""
        for chip_id, _title, boxes, through_row in self._chip_groups():
            if chip_id == criterion:
                for key in self._offered_boxes(boxes, through_row=through_row):
                    boxes[key].setChecked(True)
        if criterion == "tourney_format" and self.tourneyFormat is not None:
            self.tourneyFormat.setCurrentIndex(0)
        seats = getattr(self, "sbSeats", {})
        if criterion == "seats" and "from" in seats and "to" in seats:
            seats["from"].setValue(seats["from"].minimum())
            seats["to"].setValue(seats["to"].maximum())
        selector = getattr(self, "date_preset", None)
        if criterion == "period" and selector is not None:
            selector.setCurrentIndex(selector.findData(dp.ALL_HISTORY))

    def reset_filters(self, *_args: object) -> None:
        """Every criterion back to its default. The hero stays; nothing is loaded until Apply."""
        for criterion in [group[0] for group in self._chip_groups()] + ["tourney_format", "seats", "period"]:
            self._reset_criterion(criterion)
        # "All players" bypasses the hero in the queries, so a reset that left it checked would
        # still load everyone; its minimum-hands threshold goes back with it.
        all_players = self.cbGroups.get("allplayers")
        if all_players is not None:
            all_players.setChecked(False)
        if self.phands is not None:
            self.phands.setValue(self.phands.minimum())

    def clear_criterion(self, criterion: str) -> None:
        """Remove one applied chip: re-read the population on screen without that criterion.

        The chip describes what the report shows, so removing it reloads that same
        population with ``criterion`` back at its default -- not the draft, which may hold
        edits the user made elsewhere and has not applied. Those stay in the widgets,
        pending, so one click can neither commit nor discard them (#1087).

        The population it re-reads is the *displayed* one, never the last request: a load
        that failed, was cancelled or is still running left the previous results on screen,
        and its criteria are nobody's edit. Basing the removal on it would commit them
        silently.
        """
        displayed = self.controller.displayed
        self._reset_criterion(criterion)
        button = {1: getattr(self, "Button1", None), 2: getattr(self, "Button2", None)}.get(self.apply_button or 0)
        if displayed is None or self._applied_chips is None or button is None or not button.isEnabled():
            return  # nothing applied, or no button to load it: the reset is just another edit
        try:
            default = default_value(criterion_definition(criterion))
        except KeyError:
            return
        self._prepared = (
            displayed.state.with_value(criterion, default),
            displayed.hero,
            displayed.hero_data,
        )
        button.click()

    def _connect_pending(self) -> None:
        """Watch every control that shapes the population, for the bar's "not applied" state.

        Runs again after :meth:`rebuild`, which recreates the controls: the bar outlives
        them, and its connections were on the ones that are gone.
        """
        refresh = self._pending_refresh
        if refresh is None:
            return

        def look(*_args: object) -> None:
            refresh.start()

        for mirror in self.mirrors:
            mirror.select.selectionChanged.connect(look)
        for _criterion, _title, boxes, _through_row in self._chip_groups():
            for box in boxes.values():
                box.toggled.connect(look)  # the boxes no mirror stands in front of
        selector = getattr(self, "date_preset", None)
        if selector is not None:
            selector.currentIndexChanged.connect(look)
        for name in ("start_date", "end_date"):  # a custom range is edited here, not on the preset
            edit = getattr(self, name, None)
            if edit is not None:
                edit.dateChanged.connect(look)
        for control in (self.heroList, self.tourneyFormat):
            if control is not None:
                control.currentIndexChanged.connect(look)
        for spin in getattr(self, "sbSeats", {}).values():
            spin.valueChanged.connect(look)

    def create_active_bar(self, apply_button: int) -> ActiveFilterBar:
        """The chips bar for a report whose ``apply_button`` (1 or 2) loads it."""
        self.apply_button = apply_button
        self._name_actions()  # the report has said which button runs its query (#1088)
        chips_bar = ActiveFilterBar()
        refresh = QTimer(chips_bar)
        refresh.setSingleShot(True)
        refresh.setInterval(0)  # a cascade touches many boxes: look once, after it

        def show_pending() -> None:
            chips_bar.set_pending(self.has_pending_changes(), self.pending_criteria())

        refresh.timeout.connect(show_pending)
        self._pending_refresh = refresh
        self._connect_pending()

        def show_applied() -> None:
            chips_bar.set_chips(self.applied_chips())
            chips_bar.set_status(self.status_text())
            chips_bar.set_pending(self.has_pending_changes(), self.pending_criteria())

        self.appliedChanged.connect(show_applied)
        chips_bar.chipRemoveRequested.connect(self.clear_criterion)
        collapse = getattr(self, "sidebar_collapse", None)
        if collapse is not None:
            chips_bar.enable_sidebar_toggle(collapse.collapsed)
            chips_bar.sidebarToggleRequested.connect(collapse.toggle)
            collapse.collapsedChanged.connect(chips_bar.set_sidebar_collapsed)
        if self.display.get("UseType") in {"ring", "tour"} and collapse is not None:
            from fpdb_3_legacy.quick_filter_bar import QuickFilterBar

            chips_bar.quick_filters = QuickFilterBar(self, collapse, chips_bar)
        return chips_bar

    # -- presets: the filters as a FilterState (#951) -----------------------

    def report_scope(self) -> Scope:
        """Cash or tournament, from the report's own flags."""
        return capabilities_from_display("filters", self.display).default_scope

    def capture_state(self) -> FilterState:
        """The population the sidebar describes now, as canonical ids (hero and display options excluded)."""
        values: dict[str, Any] = {}
        for criterion, _title, boxes, through_row in self._chip_groups():
            if not boxes:
                continue
            keys = self._offered_boxes(boxes, through_row=through_row)
            checked = [key for key in keys if boxes[key].isChecked()]
            if keys and len(checked) == len(keys):
                values[criterion] = Selection.all()
            else:
                values[criterion] = Selection.subset(checked)
        if self.tourneyFormat is not None:
            fmt = self.tourneyFormat.currentData()
            values["tourney_format"] = None if fmt == "all" else fmt
        seats = getattr(self, "sbSeats", {})
        if "from" in seats and "to" in seats:
            values["seats"] = RangeValue(seats["from"].value(), seats["to"].value())
        selector = getattr(self, "date_preset", None)
        if selector is not None:
            preset = selector.currentData()
            if preset == dp.CUSTOM:
                start, end = self._date_range()
                values["period"] = PeriodValue(preset, start.isoformat(), end.isoformat())
            else:
                values["period"] = PeriodValue(preset)
        return FilterState.of(values)

    def capture_edit(self) -> PresetEdit:
        """What a saved preset may take from this sidebar: the criteria it shows (#1085).

        ``capture_state`` reads every control this sidebar built; this also says
        which criteria that is. A report builds only the frames its ``display``
        flags ask for (the graph viewer has no seats control) and the hero cascade
        can leave a group with nothing to choose among, so a preset updated from
        here must keep the rest of its definition instead of describing the
        population from this screen alone.
        """
        state = self.capture_state()
        offered = self._offered_values()
        shown = set(offered) | self._single_criteria()
        return PresetEdit(
            FilterState.of({k: v for k, v in state.as_dict().items() if k in shown}),
            offered,
            self._offered_labels(),
        )

    def _offered_labels(self) -> dict[str, dict[str, str]]:
        """The name each offered value is shown under, for a preset preview (#1089)."""
        labels: dict[str, dict[str, str]] = {}
        for criterion, _title, boxes, through_row in self._chip_groups():
            keys = self._offered_boxes(boxes, through_row=through_row) if boxes else []
            if keys:
                labels[criterion] = {key: boxes[key].text() for key in keys}
        return labels

    def _offered_values(self) -> dict[str, tuple[str, ...]]:
        """The values each multi-value criterion of this report offers now.

        A group the hero cascade empties is left out: it is on screen but there is
        nothing there to choose, so it describes no edit.
        """
        offered: dict[str, tuple[str, ...]] = {}
        for criterion, _title, boxes, through_row in self._chip_groups():
            keys = self._offered_boxes(boxes, through_row=through_row) if boxes else []
            if keys:
                offered[criterion] = tuple(keys)
        return offered

    def _single_criteria(self) -> frozenset[str]:
        """The one-value criteria this report builds a control for."""
        shown = {"tourney_format"} if self.tourneyFormat is not None else set()
        seats = getattr(self, "sbSeats", {})
        if "from" in seats and "to" in seats:
            shown.add("seats")
        if getattr(self, "date_preset", None) is not None:
            shown.add("period")
        return frozenset(shown)

    def apply_state(self, state: FilterState) -> PresetOutcome:
        """Set the sidebar to ``state`` as an unapplied edit; report what it could not set.

        Criteria the state does not mention are left as they are.
        """
        outcome = PresetOutcome()
        groups = {c: (title, boxes, row) for c, title, boxes, row in self._chip_groups()}
        for criterion, value in state.as_dict().items():
            if criterion in groups and groups[criterion][1] and isinstance(value, Selection):
                title, boxes, through_row = groups[criterion]
                keys = self._offered_boxes(boxes, through_row=through_row)
                if value.mode is Mode.SUBSET:
                    lost = [v for v in value.values if v not in keys]
                    if lost:
                        outcome.unavailable[str(title)] = lost
                for key in keys:
                    boxes[key].setChecked(value.contains(key))
            elif criterion == "tourney_format" and self.tourneyFormat is not None:
                index = self.tourneyFormat.findData(value or "all")
                self.tourneyFormat.setCurrentIndex(max(index, 0))
            elif criterion == "seats" and "from" in getattr(self, "sbSeats", {}) and isinstance(value, RangeValue):
                low, high = self.sbSeats["from"], self.sbSeats["to"]
                low.setValue(low.minimum() if value.low is None else value.low)
                high.setValue(high.maximum() if value.high is None else value.high)
            elif (
                criterion == "period"
                and getattr(self, "date_preset", None) is not None
                and isinstance(value, PeriodValue)
            ):
                self._apply_period(value)
            else:
                outcome.unsupported.append(criterion_title(criterion))
        return outcome

    def _apply_period(self, value: PeriodValue) -> None:
        selector = self.date_preset
        selector.setCurrentIndex(max(selector.findData(value.preset), 0))
        if value.preset == dp.CUSTOM and value.start and value.end:
            self._set_date_range(date.fromisoformat(value.start), date.fromisoformat(value.end))
            self._sync_date_preset()

    def preset_repository(self) -> PresetRepository | None:
        """The saved presets of this database, through the configuration; None without one."""
        getter, setter = getattr(self.conf, "get_filter_presets", None), getattr(self.conf, "set_filter_presets", None)
        if not callable(getter) or not callable(setter):
            return None
        return PresetRepository(getter, setter, database=getattr(self.conf, "db_selected", None))

    def create_presets_frame(self) -> QWidget | None:
        repository = self.preset_repository()
        if repository is None:
            return None
        self.preset_bar = PresetBar(self, repository, self.report_scope())
        return self.preset_bar

    def getNumHands(self) -> int:
        """Get the number of hands filter value."""
        return self.phands.value() if self.phands else 0

    def getNumTourneys(self) -> int:
        """Get the number of tournaments filter value."""
        return 0

    def getGraphOps(self) -> list[str]:
        """Get selected graph options."""
        return [g for g in self.cbGraphops if self.cbGraphops[g].isChecked()]

    def _phh_players(self) -> list[str]:
        """The PHH players to offer; none when the source cannot be read -- a filter is
        never lost to it (a failed read is rolled back, so the next query still runs).

        Its configured hero aliases come first (#423), as a room lists its own; the
        source is still offered only once it holds hands.
        """
        try:
            players = phh_source_players(self.db_cursor, str(self.sql.query.get("placeholder", "%s")))
        except Exception:  # noqa: BLE001 - optional entries: the rooms' filters come first.
            log.debug("The PHH data source could not be read for the filters", exc_info=True)
            self.end_read_transaction()
            return []
        if not players:
            return []
        getter = getattr(self.conf, "get_data_source_hero_aliases", None)
        aliases = list(getter(PHH_SITE_NAME)) if callable(getter) else []
        return [*aliases, *(name for name in players if name not in aliases)]

    def filter_sites(self) -> list[str]:
        """The sites a filter offers: the configured rooms, then the PHH data source if stored."""
        sites = list(self.conf.get_supported_sites())
        if PHH_SITE_NAME in self.siteid:
            sites.append(PHH_SITE_NAME)
        return sites

    def getSites(self) -> list[str]:
        """Get selected sites."""
        if (values := self._population_values("sites", self.cbSites, through_row=True)) is not None:
            return values
        return [s for s in self.cbSites if self.cbSites[s].isChecked() and self.cbSites[s].isEnabled()]

    def getPositions(self) -> list[str]:
        """Get selected positions."""
        if (values := self._population_values("positions", self.cbPositions)) is not None:
            return values
        return [p for p in self.cbPositions if self.cbPositions[p].isChecked() and self.cbPositions[p].isEnabled()]

    def getTourneyCat(self) -> list[str]:
        """Get selected tournament categories."""
        if (values := self._population_values("tourney_category", self.cbTourneyCat)) is not None:
            return values
        return [g for g in self.cbTourneyCat if self.cbTourneyCat[g].isChecked()]

    def getTourneyLim(self) -> list[str]:
        """Get selected tournament limits."""
        if (values := self._population_values("tourney_limit", self.cbTourneyLim)) is not None:
            return values
        return [g for g in self.cbTourneyLim if self.cbTourneyLim[g].isChecked()]

    def getTourneyBuyin(self) -> list[str]:
        """Get selected tournament buyins."""
        if (values := self._population_values("buyin", self.cbTourneyBuyin)) is not None:
            return values
        return [g for g in self.cbTourneyBuyin if self.cbTourneyBuyin[g].isChecked()]

    def getTourneyTypes(self) -> list[str]:
        """Get selected tournament types."""
        if (values := self._population_values("tourney_type", self.cbTourney)) is not None:
            return values
        return [g for g in self.cbTourney if self.cbTourney[g].isChecked()]

    def getGames(self) -> list[str]:
        """Get selected games."""
        if (values := self._population_values("games", self.cbGames)) is not None:
            return values
        return [g for g in self.cbGames if self.cbGames[g].isChecked() and self.cbGames[g].isEnabled()]

    def getCards(self) -> dict[str, Any]:
        """Get selected cards filter."""
        return self.cards

    def getCurrencies(self) -> list[str]:
        """Get selected currencies."""
        if (values := self._population_values("currencies", self.cbCurrencies)) is not None:
            return values
        return [c for c in self.cbCurrencies if self.cbCurrencies[c].isChecked() and self.cbCurrencies[c].isEnabled()]

    def getSiteIds(self) -> dict[str, int]:
        """Get site IDs mapping."""
        return self.siteid

    def _hero_selection(self) -> tuple[Any, str]:
        """The hero a load queries as ``(item data, item text)``: its own, else the widget's.

        A load in flight carries the hero it was started with (#1087): an automatic reload,
        a drill-down or a chip removal must read the hero of the population it loads, not
        whichever hero the combo shows by the time the query is built.
        """
        request = self._query_request()
        if request is not None:
            return request.hero_data, request.hero
        if self.heroList is None:
            return None, ""
        return self.heroList.currentData(), self.heroList.currentText()

    def getHeroes(self) -> dict[str, str]:
        """Get selected hero as ``{site: hero}``.

        Returns ``{}`` when a multiroom profile is selected (handled separately
        via :meth:`get_selected_hero_profile`).
        """
        data, _text = self._hero_selection()
        if data == ALL_ROOMS or isinstance(data, tuple) and data and data[0] == "profile":
            return {}
        if isinstance(data, tuple) and data and data[0] == "site":
            site = data[1]
            hero = ""
            if site in self.conf.supported_sites:
                hero = self.conf.supported_sites[site].screen_name
            return {site: hero}
        if isinstance(data, tuple) and data and data[0] == "site_alias":
            site = data[1]
            hero = data[2]
            return {site: hero}
        # Legacy fallback: parse the display text "name on site".
        selected_text = _text
        if selected_text and " on " in selected_text:
            hero, _, site = selected_text.partition(" on ")
            return {site: hero}
        return {}

    def get_selected_hero_profile(self):
        """Return the selected multiroom :class:`HeroProfile`, or ``None``."""
        data, _text = self._hero_selection()
        if data == ALL_ROOMS:
            return all_rooms_profile(self.conf, getattr(self, "_all_rooms_profile_name", None))
        if isinstance(data, tuple) and data and data[0] == "profile":
            self._all_rooms_profile_name = data[1]
            getter = getattr(self.conf, "get_hero_profiles", None)
            if callable(getter):
                return getter().get(data[1])
        return None

    def get_selected_players(self) -> list[tuple[str, int]]:
        """``(site, playerId)`` for every player the reports read, in order (#434).

        A hero profile: every player it links, on each of its sites still checked. A
        room alias or a PHH player: the players ``Database.get_selected_player_ids``
        resolves on each site checked -- for a room, every hero alias configured there,
        as the filters and the Hand Viewer read. A player is listed once. A filter
        that offers no sites restricts none.
        """
        sites = self.getSites() if self.cbSites else None
        if (profile := self.get_selected_hero_profile()) is not None:
            pairs = [
                (self._offered_site(site) or site, pid)
                for site, pids in self.db.get_hero_player_ids_by_site(profile).items()
                for pid in pids
            ]
            if sites is not None:
                pairs = [(site, pid) for site, pid in pairs if site in sites]
        else:
            heroes = self.getHeroes()
            pairs = [
                (site, int(pid))
                for site in (sites if sites is not None else list(heroes))
                if heroes.get(site)
                for pid in self.db.get_selected_player_ids(site, heroes[site])
            ]
        seen: set[int] = set()
        players = []
        for site, pid in pairs:
            if pid not in seen:
                seen.add(pid)
                players.append((site, pid))
        return players

    def get_selected_identities(self) -> list[tuple[str, str]]:
        """``(site, name)`` of every player the reports read, as the analytics filters name them.

        Each player's own site -- "PokerStars.FR" for an account a "PokerStars"
        selection resolves to -- so a name on another room is never read.
        """
        identities = []
        for _site, pid in self.get_selected_players():
            if (identity := self.db.get_player_identity(pid)) is not None:
                identities.append(identity)
        return identities

    def _offered_site(self, site: str) -> str | None:
        """The site checkbox standing for *site*: its own, else the room or skin it belongs to."""
        if site in self.cbSites:
            return site
        wanted = site.lower().replace(" ", "").replace(".", "").replace("-", "")
        for offered in self.cbSites:
            key = offered.lower().replace(" ", "").replace(".", "").replace("-", "")
            if wanted.startswith(key) or key.startswith(wanted):
                return offered
        return None

    def get_hero_for_site(self, sitename: str, hand: Any = None) -> str | None:
        """Resolve hero name for the given sitename, mapping site variants if needed.

        If a hand object is provided, matches the exact alias that participated in the hand.
        """
        if hand and hasattr(hand, "players") and hand.players:
            # Resolve the base site name first
            site_name = None
            if sitename in self.conf.supported_sites:
                site_name = sitename
            else:
                norm_s = sitename.lower().replace(" ", "").replace(".", "").replace("-", "")
                for site in self.conf.get_supported_sites():
                    norm_parent = site.lower().replace(" ", "").replace(".", "").replace("-", "")
                    if norm_s.startswith(norm_parent) or norm_parent.startswith(norm_s):
                        site_name = site
                        break
            is_source = getattr(self.conf, "is_data_source", None)
            if site_name is None and callable(is_source) and is_source(sitename):
                site_name = sitename  # a data source (PHH) names its hero aliases itself (#423)
            if site_name:
                aliases = list(self.conf.get_hero_aliases(site_name))
                # A selected hero profile names its own alias on each site, which need not
                # be a configured alias there too (a PHH link, #423): getHeroes() is empty
                # for a profile, so without this the hand had no hero and was dropped.
                profile = self.get_selected_hero_profile()
                if profile is not None:
                    linked = profile.aliases_by_site().get(site_name, [])
                    aliases.extend(alias for alias in linked if alias not in aliases)
                player_names = {p[1] for p in hand.players if len(p) > 1}
                for alias in aliases:
                    if alias in player_names:
                        return alias

        heroes = self.getHeroes()
        if not heroes:
            return None
        if sitename in heroes:
            return heroes[sitename]
        norm_s = sitename.lower().replace(" ", "").replace(".", "").replace("-", "")
        for site, hero in heroes.items():
            norm_parent = site.lower().replace(" ", "").replace(".", "").replace("-", "")
            if norm_s.startswith(norm_parent) or norm_parent.startswith(norm_s):
                return hero
        if len(heroes) == 1:
            return list(heroes.values())[0]
        return None

    def getLimits(self) -> list[str]:
        """Get selected limits."""
        return [
            limit for limit in self.cbLimits if self.cbLimits[limit].isChecked() and self.cbLimits[limit].isEnabled()
        ]

    def getType(self) -> str | None:
        """Get filter type."""
        return self.type

    def getSeats(self) -> dict[str, Any]:
        """Get seats filter configuration."""
        request = self._query_request()
        seats = request.state.get("seats") if request is not None else None
        if isinstance(seats, RangeValue):
            spins = getattr(self, "sbSeats", {})
            return {
                key: (spins[key].minimum() if bound is None else bound)
                for key, bound in (("from", seats.low), ("to", seats.high))
                if key in spins
            }
        result = {}
        if "from" in self.sbSeats:
            result["from"] = self.sbSeats["from"].value()
        if "to" in self.sbSeats:
            result["to"] = self.sbSeats["to"].value()
        return result

    def getGroups(self) -> list[str]:
        """Get selected groups."""
        return [g for g in self.cbGroups if self.cbGroups[g].isChecked()]

    def getDates(self) -> tuple[str, str]:
        """The date window to query, resolved once per load (#942, #1087).

        Today, Last 7 days... are relative, and a tab left open past the start of the next
        poker day must not query the day before. Recomputing them on every call had the
        opposite defect: a load that read the dates twice -- the Hand Viewer's hand ids,
        then its page -- could straddle midnight and query two windows. The window is
        frozen with the request, so one load reads one window.
        """
        # The widget is only asked for its dates once it is built; a partially built one
        # (and the duck-typed host of the preset tests) simply resolves them.
        request = getattr(self, "last_request", None)
        controller = getattr(self, "controller", None)
        if (
            request is not None
            and request.window is not None
            and getattr(controller, "status", None) is LoadStatus.LOADING
        ):
            return request.window
        return _query_window(self)

    def fillCardsFrame(self, frame: QGroupBox) -> None:
        """Fill the cards frame with controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        grid = QGridLayout()
        vbox1.addLayout(grid)
        self.createCardsWidget(grid)

        hbox = QHBoxLayout()
        vbox1.addLayout(hbox)
        self.createCardsControls(hbox)

        self.cards = {}
        for i, j in itertools.product(range(2, 15), range(2, 15)):
            for s in ["s", "o"]:
                if i >= j:
                    hand = f"{i}{j}{s}"
                    self.cards[hand] = False

    def registerButton1Name(self, title: str) -> None:
        """Register button 1 name."""
        self.Button1.setText(title)

    def _releasing_read_locks(self, callback: Any, button: int | None = None) -> Any:
        """Wrap a filter button's callback so it cannot leave a read open.

        Every tab reaches its data through one of these two buttons, so this is
        the one place that sees them all -- including tabs written later. The
        alternative was a rollback at the end of each tab's refresh method,
        which is the same fix repeated seven times and forgotten the eighth.

        The rollback runs even when the callback raises: a refresh that failed
        is exactly the one leaving a transaction behind, and on PostgreSQL an
        aborted transaction poisons every later query on that connection until
        it ends.

        The wrapper has to declare the argument and then decide for itself who
        gets it. PySide reads a slot's own signature to choose what to send,
        and a wrapper replaces the signature it is standing in for: ``def
        run(*args)`` counts as taking none, so Qt sends nothing and the nine
        refreshes that require ``checkState`` get called with no argument at
        all. Declaring ``checked`` makes Qt send it; forwarding it only to a
        callback with room for it keeps the three that take none (both
        exportGraph, and GuiTourneyPlayerStats.refreshStats) working. Between
        them those two rules reproduce exactly what Qt did before the wrapper
        existed.
        """
        wanted = _accepted_positional_count(callback)

        def run(checked: bool = False) -> Any:
            applies = button is not None and button == self.apply_button
            if applies:
                self._in_callback = self._begin_load()  # the one request this click queries (#1087)
            try:
                return callback(*(checked,)[:wanted])
            finally:
                self.end_read_transaction()
                if applies:
                    self._in_callback = None
                    self.appliedChanged.emit()

        return run

    def registerButton1Callback(self, callback: Any) -> None:
        """Register button 1 callback."""
        self.Button1.clicked.connect(self._releasing_read_locks(callback, 1))
        self.Button1.setEnabled(True)
        self.callback["button1"] = callback

    def registerButton2Name(self, title: str) -> None:
        """Register button 2 name."""
        self.Button2.setText(title)

    def registerButton2Callback(self, callback: Any) -> None:
        """Register button 2 callback."""
        self.Button2.clicked.connect(self._releasing_read_locks(callback, 2))
        self.Button2.setEnabled(True)
        self.callback["button2"] = callback

    def registerCardsCallback(self, callback: Any) -> None:
        """Register cards callback."""
        self.callback["cards"] = callback

    def register_toolbar_action(
        self, chips_bar: ActiveFilterBar, title: str, callback: Any, tooltip: str = ""
    ) -> QToolButton:
        """Put an action of the report in its toolbar, beside the results (#1088).

        Export does not load anything: it saves what the graph on screen shows. Sitting
        under the filters, next to the button that does load, it looked like a second way
        to run the report. It reads the current result, never the draft, and it is wrapped
        like every other button of this panel so it cannot leave a read open.

        The bar keeps the button across its rebuilds, so nothing here has to remember the
        callback: a rebuild that dropped it, or kept a second copy, is not something this
        panel could fix up from a dictionary of its own (#1088).
        """
        run = self._releasing_read_locks(callback)  # no button: this click starts no load
        return chips_bar.add_action(title, tooltip, run)

    def __set_tourney_type_select(self, *_args: object, checkbox: QCheckBox, tourney_type: str) -> None:
        """Set tourney type selection."""
        self.tourneyTypes[tourney_type] = checkbox.isChecked()
        log.debug(
            "self.tourney_types[%s] set to %s",
            tourney_type,
            self.tourneyTypes[tourney_type],
        )

    def createTourneyTypeLine(self, hbox: QHBoxLayout, tourney_type: str) -> None:
        """Create tournament type line."""
        cb = QCheckBox(str(tourney_type))
        cb.clicked.connect(
            partial(self.__set_tourney_type_select, checkbox=cb, tourney_type=tourney_type),
        )
        hbox.addWidget(cb)
        cb.setChecked(True)

    def createCardsWidget(self, grid: QGridLayout) -> None:
        """Create the cards selection widget."""
        grid.setSpacing(0)
        for i in range(13):
            for j in range(13):
                abbr = Card.card_map_abbr[j][i]
                b = QPushButton("")
                import platform

                if platform.system() == "Darwin":
                    b.setStyleSheet("QPushButton {border-width:0;margin:6;padding:0;}")
                else:
                    b.setStyleSheet("QPushButton {border-width:0;margin:0;padding:0;}")
                b.clicked.connect(
                    partial(self.__toggle_card_select, widget=b, card=abbr),
                )
                self.cards[abbr] = False
                self.__toggle_card_select(widget=b, card=abbr)
                grid.addWidget(b, j, i)

    def createCardsControls(self, hbox: QHBoxLayout) -> None:
        """Create cards control buttons."""
        selections = [_("All"), _("Suited"), _("Off Suit")]
        for s in selections:
            cb = QCheckBox(s)
            cb.clicked.connect(self.__set_cards)
            hbox.addWidget(cb)

    def __card_select_bgcolor(self, card: str, selected: bool) -> str | None:  # noqa: FBT001
        """Get card selection background color."""
        pair_card_length = 2  # Length of pocket pair cards (e.g., "AA", "KK")
        s_on = "red"
        s_off = "orange"
        o_on = "white"
        o_off = "lightgrey"
        p_on = "blue"
        p_off = "lightblue"
        if len(card) == pair_card_length:
            return p_on if selected else p_off
        if card[2] == "s":
            return s_on if selected else s_off
        if card[2] == "o":
            return o_on if selected else o_off
        return None

    def __toggle_card_select(self, *_args: object, widget: QCheckBox, card: str) -> None:
        """Toggle card selection."""
        font = widget.font()
        font.setPointSize(10)
        widget.setFont(font)
        widget.setText(card)
        self.cards[card] = not self.cards[card]
        if "cards" in self.callback:
            self.callback["cards"](card)

    def __set_cards(self, _check_state: bool) -> None:  # noqa: FBT001
        """Set cards selection state."""

    def __set_checkboxes(self, *_args: object, check_boxes: dict[str, QCheckBox], set_state: bool) -> None:
        """Set checkbox states.

        ``*_args`` absorbs the optional ``checked`` bool from the QPushButton.clicked
        signal: PySide6 invokes ``functools.partial`` slots with zero positional args
        (clicked's bool has a default), so the bound ``check_boxes``/``set_state`` must
        be keyword-only to survive being called with no positional arguments.
        """
        for checkbox in list(check_boxes.values()):
            checkbox.setChecked(set_state)

    def __select_limit(self, *_args: object, limit: str) -> None:
        """Select only the limits of the given type (FL, NL, PL, Cap, HP, AoF).

        Acts as an exclusive quick-filter next to All/None: check every stake of
        this limit type and uncheck the rest. Setting only the matching boxes to
        True was a no-op because every limit checkbox starts checked.
        """
        for limit_key, checkbox in list(self.cbLimits.items()):
            checkbox.setChecked(limit_key.endswith(limit))

    def fillPlayerFrame(self, frame: QGroupBox, display: dict[str, Any]) -> None:  # noqa: PLR0915, C901, PLR0912
        """Fill the player selection frame with hero selection controls."""
        vbox = QVBoxLayout()
        frame.setLayout(vbox)
        self.heroList = QComboBox()
        # "name on Site" is long: sized by its longest entry it would widen the whole sidebar (#951).
        self.heroList.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.heroList.setMinimumContentsLength(12)

        for _count, site in enumerate(self.conf.get_supported_sites(), start=1):
            aliases = self.conf.get_hero_aliases(site)
            primary_name = aliases[0] if aliases else self.conf.supported_sites[site].screen_name
            self.leHeroes[site] = QLineEdit(primary_name)

            for alias in aliases:
                self.heroList.addItem(resolve_site_icon(site), f"{alias} on {site}", ("site_alias", site, alias))
        for name in self.phh_players:
            self.heroList.addItem(
                resolve_site_icon(PHH_SITE_NAME), f"{name} on {PHH_SITE_NAME}", ("site_alias", PHH_SITE_NAME, name)
            )

        # Multiroom hero profiles (aggregate a player's identity across rooms).
        getter = getattr(self.conf, "get_hero_profiles", None)
        if callable(getter):
            for name in getter():
                self.heroList.addItem(f"[Profile] {name}", ("profile", name))
            self.heroList.addItem(_("All rooms"), ALL_ROOMS)

        vbox.addWidget(self.heroList)
        self.heroList.currentTextChanged.connect(self.update_filters_for_hero)
        if self.display.get("UseType") in {"ring", "tour"}:
            native_totals = QPushButton(_("Native totals"))
            native_totals.setEnabled(self.heroList.currentData() == ALL_ROOMS)
            self.heroList.currentIndexChanged.connect(
                lambda _index: native_totals.setEnabled(self.heroList.currentData() == ALL_ROOMS)
            )
            native_totals.clicked.connect(self.show_native_totals)
            vbox.addWidget(native_totals)

        if display.get("GroupsAll"):
            self.cbGroups["allplayers"] = QCheckBox(self.filterText["groupsall"])
            vbox.addWidget(self.cbGroups["allplayers"])
            self.phands = QSpinBox()
            self.phands.setMaximum(int(1e5))
            minimum_hands = QFormLayout()
            minimum_hands.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
            minimum_hands.addRow(_("Min # Hands:"), self.phands)
            vbox.addLayout(minimum_hands)

        refresh_button = WrappingButton(_("Refresh Filters"))
        refresh_button.clicked.connect(self.update_filters_for_hero)
        vbox.addWidget(refresh_button)

    def show_native_totals(self):
        """Open the offline breakdown for the selected All rooms profile."""
        from fpdb_3_legacy.native_room_totals_dialog import show_native_totals

        if self._hero_selection()[0] == ALL_ROOMS:
            show_native_totals(self)

    def fillSitesFrame(self, frame: QGroupBox) -> None:
        """Fill the sites frame with site selection checkboxes."""
        vbox = QVBoxLayout()
        frame.setLayout(vbox)

        for site in self.filter_sites():
            self.cbSites[site] = QCheckBox(site)
            self.cbSites[site].setChecked(True)

            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)

            icon_label = QLabel()
            icon_label.setFixedSize(20, 20)
            icon_label.setPixmap(resolve_site_icon(site).pixmap(20, 20))
            row_layout.addWidget(icon_label)
            row_layout.addWidget(self.cbSites[site], 1)
            vbox.addWidget(row)

    def fillTourneyTypesFrame(self, frame: QGroupBox) -> None:
        """Fill the tournament types frame with tournament selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        self.db_cursor.execute("SELECT DISTINCT tourneyName FROM Tourneys")
        result = self.db_cursor.fetchall()
        log.debug("Select distint tourney name %s", result)
        self.gameList = QComboBox()
        for count, _game in enumerate(result, start=0):
            game = str(_game)
            if game == "(None,)":
                game = '("None",)'
                game = game.replace("(", "")
                game = game.replace(",", "")
                game = game.replace(")", "")
            else:
                game = game.replace("(", "")
                game = game.replace(",", "")
                game = game.replace(")", "")

            log.debug("game %s", game)
            if game != '"None"':
                self.gameList.insertItem(count, game)
            else:
                self.gameList.insertItem(count, game)

        if len(result) >= 1:
            for line in result:
                if str(line) == "(None,)":
                    self.cbTourney[line[0]] = QCheckBox("None")
                    self.cbTourney[line[0]].setChecked(True)
                    vbox1.addWidget(self.cbTourney[line[0]])
                else:
                    self.cbTourney[line[0]] = QCheckBox(line[0])
                    self.cbTourney[line[0]].setChecked(True)
                    vbox1.addWidget(self.cbTourney[line[0]])

        else:
            log.debug("No games returned from database")

    def fillTourneyCatFrame(self, frame: QGroupBox) -> None:
        """Fill the tournament category frame with category selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        self.db_cursor.execute("SELECT DISTINCT category FROM TourneyTypes")
        result = self.db_cursor.fetchall()
        log.debug("show category from tourney %s", result)
        self.gameList = QComboBox()
        for count, _game in enumerate(result, start=0):
            game = str(_game)
            if game == "(None,)":
                game = '("None",)'
                game = game.replace("(", "")
                game = game.replace(",", "")
                game = game.replace(")", "")
            else:
                game = game.replace("(", "")
                game = game.replace(",", "")
                game = game.replace(")", "")

            log.debug(" game %s", game)
            if game != '"None"':
                self.gameList.insertItem(count, game)
            else:
                self.gameList.insertItem(count, game)

        if len(result) >= 1:
            for line in result:
                if str(line) == "(None,)":
                    self.cbTourneyCat[line[0]] = QCheckBox("None")
                    self.cbTourneyCat[line[0]].setChecked(True)
                    vbox1.addWidget(self.cbTourneyCat[line[0]])
                else:
                    self.cbTourneyCat[line[0]] = QCheckBox(line[0])
                    self.cbTourneyCat[line[0]].setChecked(True)
                    vbox1.addWidget(self.cbTourneyCat[line[0]])

        else:
            log.debug("No games returned from database")

    def fillTourneyLimFrame(self, frame: QGroupBox) -> None:
        """Fill the tournament limits frame with limit type selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        self.db_cursor.execute("SELECT DISTINCT limitType FROM TourneyTypes")
        result = self.db_cursor.fetchall()
        log.debug("show limit from from tourney %s", result)
        self.gameList = QComboBox()
        for count, _game in enumerate(result, start=0):
            game = str(_game)
            if game == "(None,)":
                game = '("None",)'
                game = game.replace("(", "")
                game = game.replace(",", "")
                game = game.replace(")", "")
            else:
                game = game.replace("(", "")
                game = game.replace(",", "")
                game = game.replace(")", "")

            log.debug("game %s", game)
            if game != '"None"':
                self.gameList.insertItem(count, game)
            else:
                self.gameList.insertItem(count, game)

        if len(result) >= 1:
            for line in result:
                if str(line) == "(None,)":
                    self.cbTourneyLim[line[0]] = QCheckBox("None")
                    self.cbTourneyLim[line[0]].setChecked(True)
                    vbox1.addWidget(self.cbTourneyLim[line[0]])
                else:
                    self.cbTourneyLim[line[0]] = QCheckBox(line[0])
                    self.cbTourneyLim[line[0]].setChecked(True)
                    vbox1.addWidget(self.cbTourneyLim[line[0]])

        else:
            log.debug("No games returned from database")

    def fillTourneyBuyinFrame(self, frame: QGroupBox) -> None:
        """Fill the tournament buyin frame with buyin selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        self.db_cursor.execute("SELECT DISTINCT buyin, fee, currency FROM TourneyTypes")
        result = self.db_cursor.fetchall()

        if len(result) >= 1:
            for _count, (buyin, fee, currency) in enumerate(result):
                value = UNKNOWN_BUYIN_KEY if buyin is None and fee is None else tourney_buyin_key(buyin, fee, currency)
                self.cbTourneyBuyin[value] = QCheckBox(buyin_option(value).label)
                self.cbTourneyBuyin[value].setChecked(True)
            self.mirrors.append(
                CheckboxMirror(
                    frame,
                    vbox1,
                    self.cbTourneyBuyin,
                    group_of=lambda key: buyin_option(key).group,
                    sort_key_of=lambda key: buyin_option(key).sort_key,
                    name=_("Buy-in"),
                ),
            )
        else:
            log.info("No buy-ins returned from database")

    def fillGamesFrame(self, frame: QGroupBox) -> None:
        """Fill the games frame with game variant selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        self.db_cursor.execute(self.sql.query["getGames"])
        result = self.db_cursor.fetchall()
        log.debug("get games %s", result)
        self.gameList = QComboBox()
        for count, _game in enumerate(result, start=0):
            game = str(_game)
            game = game.replace("(", "")
            game = game.replace(",", "")
            game = game.replace(")", "")
            log.debug("game %s", game)
            self.gameList.insertItem(count, game)

        if len(result) >= 1:
            # A category with no display name of its own is shown under the
            # name the database uses. It used to raise instead, and every
            # screen that lists games -- cash statistics, the hand viewer, the
            # session viewer -- stopped opening the moment a hand of an
            # unlisted game reached the database.
            for line in sorted(result, key=lambda game: self.gameName.get(game[0], game[0])):
                self.cbGames[line[0]] = QCheckBox(self.gameName.get(line[0], line[0]))
                self.cbGames[line[0]].setChecked(True)
            self.mirrors.append(CheckboxMirror(frame, vbox1, self.cbGames, name=_("Games")))
        else:
            log.debug("No games returned from database")

    def fillTourneyFrame(self, frame: QGroupBox) -> None:
        """Fill the tournament frame with tournament selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        self.db_cursor.execute(self.sql.query["getTourneyNames"])
        result = self.db_cursor.fetchall()
        log.debug("get tourney name %s", result)
        self.gameList = QComboBox()
        for count, _game in enumerate(result, start=0):
            game = str(_game)
            game = game.replace("(", "")
            game = game.replace(",", "")
            game = game.replace(")", "")
            self.gameList.insertItem(count, game)

    def fillPositionsFrame(self, frame: QGroupBox, _display: dict[str, Any]) -> None:
        """Fill the positions frame with position selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        result: list[list[Any]] = [[position] for position in POSITION_FILTER_VALUES]
        res_count = len(result)

        if res_count > 0:
            v_count = 0
            col_count = 4
            hbox: QHBoxLayout | None = None
            for line in result:
                if v_count == 0:
                    hbox = QHBoxLayout()
                    vbox1.addLayout(hbox)

                line_str = str(line[0])
                self.cbPositions[line_str] = QCheckBox(line_str)
                self.cbPositions[line_str].setChecked(True)
                assert hbox is not None
                hbox.addWidget(self.cbPositions[line_str])

                v_count += 1
                if v_count == col_count:
                    v_count = 0

            dif = res_count % col_count
            while dif > 0:
                fillbox = QVBoxLayout()
                assert hbox is not None
                hbox.addLayout(fillbox)
                dif -= 1

            if res_count > 1:
                hbox = QHBoxLayout()
                vbox1.addLayout(hbox)
                hbox.addStretch()

                btn_all = QPushButton(self.filterText["positionsall"])
                btn_all.clicked.connect(
                    partial(
                        self.__set_checkboxes,
                        check_boxes=self.cbPositions,
                        set_state=True,
                    ),
                )
                hbox.addWidget(btn_all)

                btn_none = QPushButton(self.filterText["positionsnone"])
                btn_none.clicked.connect(
                    partial(
                        self.__set_checkboxes,
                        check_boxes=self.cbPositions,
                        set_state=False,
                    ),
                )
                hbox.addWidget(btn_none)
                hbox.addStretch()
        else:
            log.debug("No positions returned from database")

    def fillHoleCardsFrame(self, frame: QGroupBox) -> None:
        """Fill the hole cards frame with card selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        grid = QGridLayout()
        vbox1.addLayout(grid)
        self.createCardsWidget(grid)

        hbox = QHBoxLayout()
        vbox1.addLayout(hbox)
        self.createCardsControls(hbox)

    def fillCurrenciesFrame(self, frame: QGroupBox) -> None:
        """Fill the currencies frame with currency selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        self.db_cursor.execute(self.sql.query["getCurrencies"])
        result = self.db_cursor.fetchall()
        if len(result) >= 1:
            for line in result:
                cname = self.currencyName[line[0]] if line[0] in self.currencyName else line[0]
                self.cbCurrencies[line[0]] = QCheckBox(cname)
                self.cbCurrencies[line[0]].setChecked(True)
            self.mirrors.append(CheckboxMirror(frame, vbox1, self.cbCurrencies, name=_("Currencies")))
        else:
            log.info("No currencies returned from database")

    def fillLimitsFrame(self, frame: QGroupBox, display: dict[str, Any]) -> None:
        """Fill the limits frame with betting limit selection controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        self.db_cursor.execute(self.sql.query["getCashLimits"])
        result = self.db_cursor.fetchall()
        limits_found = set()
        types_found = set()

        if len(result) >= 1:
            for line in result:
                if "UseType" in self.display and line[0] != self.display["UseType"]:
                    continue
                # A NULL bigBlind (#1311) keys as "None<limitType>", the
                # unknown-stakes box; str(None) would spell it the same way,
                # but the constant says it on purpose.
                name = (UNKNOWN_BIG_BLIND_KEY if line[2] is None else str(line[2])) + line[1]
                limits_found.add(line[1])
                self.cbLimits[name] = QCheckBox(stake_option(name).label)
                self.cbLimits[name].setChecked(True)
                types_found.add(line[0])
                self.type = line[0]
            self.mirrors.append(
                CheckboxMirror(
                    frame,
                    vbox1,
                    self.cbLimits,
                    group_of=lambda key: stake_option(key).group,
                    sort_key_of=lambda key: stake_option(key).sort_key,
                    name=_("Limits"),
                ),
            )
            if "LimitSep" in display and display["LimitSep"] and len(result) >= MIN_ITEMS_FOR_CONTROLS:
                hbox = QHBoxLayout()
                vbox1.addLayout(hbox)
                hbox.addStretch()

                if "LimitType" in display and display["LimitType"] and len(limits_found) > 1:
                    for limit in limits_found:
                        # A stored type without a label still gets its button.
                        btn = QPushButton(self.filterText.get("limits" + limit.upper(), limit.upper()))
                        btn.clicked.connect(partial(self.__select_limit, limit=limit))
                        hbox.addWidget(btn)

                hbox.addStretch()
        else:
            log.debug("No games returned from database")

        if "Type" in display and display["Type"] and "ring" in types_found and "tour" in types_found:
            self.type = "ring"

    def fillGraphOpsFrame(self, frame: QGroupBox) -> None:
        """Fill the graph operations frame with graph option controls."""
        vbox1 = QVBoxLayout()
        frame.setLayout(vbox1)

        hbox1 = QHBoxLayout()
        vbox1.addLayout(hbox1)

        label = QLabel(_("Show Graph In:"))
        hbox1.addWidget(label)

        self.cbGraphops["$"] = QRadioButton("$$", frame)
        hbox1.addWidget(self.cbGraphops["$"])
        self.cbGraphops["$"].setChecked(True)

        self.cbGraphops["BB"] = QRadioButton("BB", frame)
        hbox1.addWidget(self.cbGraphops["BB"])

        self.cbGraphops["showdown"] = QCheckBox(_("Showdown Winnings"))
        vbox1.addWidget(self.cbGraphops["showdown"])

        self.cbGraphops["nonshowdown"] = QCheckBox(_("Non-Showdown Winnings"))
        vbox1.addWidget(self.cbGraphops["nonshowdown"])

        self.cbGraphops["nosplash"] = QCheckBox(_("Net profit excluding splash pots"))
        vbox1.addWidget(self.cbGraphops["nosplash"])

        self.cbGraphops["ev"] = QCheckBox(_("EV"))
        vbox1.addWidget(self.cbGraphops["ev"])

    def fillSeatsFrame(self, frame: QGroupBox) -> None:
        """Fill the seats frame with seat range selection controls."""
        hbox = QHBoxLayout()
        frame.setLayout(hbox)

        lbl_from = QLabel(self.filterText["seatsbetween"])
        lbl_to = QLabel(self.filterText["seatsand"])

        adj1 = QSpinBox()
        adj1.setRange(2, 10)
        adj1.setValue(2)
        adj1.valueChanged.connect(partial(self.__seats_changed, which="from"))

        adj2 = QSpinBox()
        adj2.setRange(2, 10)
        adj2.setValue(10)
        adj2.valueChanged.connect(partial(self.__seats_changed, which="to"))

        hbox.addStretch()
        hbox.addWidget(lbl_from)
        hbox.addWidget(adj1)
        hbox.addWidget(lbl_to)
        hbox.addWidget(adj2)
        hbox.addStretch()

        self.sbSeats["from"] = adj1
        self.sbSeats["to"] = adj2

    def fillGroupsFrame(self, frame: QGroupBox, display: dict[str, Any]) -> None:
        """Fill the groups frame with grouping option controls."""
        vbox = QVBoxLayout()
        frame.setLayout(vbox)

        self.cbGroups["limits"] = QCheckBox(self.filterText["limitsshow"])
        vbox.addWidget(self.cbGroups["limits"])

        self.cbGroups["posn"] = QCheckBox(self.filterText["posnshow"])
        vbox.addWidget(self.cbGroups["posn"])

        if display.get("SeatSep"):
            self.cbGroups["seats"] = QCheckBox(self.filterText["seatsshow"])
            vbox.addWidget(self.cbGroups["seats"])

    def fillDateFrame(self, frame: QGroupBox) -> None:
        """Fill the date frame: a range selector, and From/To fields for a custom range (#942).

        "All history" keeps the 1970..2100 bounds the queries always used, without
        showing them. The presets set both dates; Custom shows them with a full year
        and an inline calendar, in place of the former Cal and Reset buttons.
        """
        table = QGridLayout()
        frame.setLayout(table)

        self._syncing_dates = False
        self.date_preset = QComboBox()
        for preset in dp.PRESETS:
            self.date_preset.addItem(period_label(preset), preset)
        self.date_preset.setToolTip(_("Hands played in this range, by poker day"))
        # Sized by its longest item it would widen the whole sidebar in a language whose
        # words are longer than these (#1088): it takes the room its row gives it and elides,
        # the popup still listing every range in full.
        self.date_preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.date_preset.setMinimumContentsLength(8)
        # No "Range:" label: the row's own name is the name of this criterion (#1088).
        table.addWidget(self.date_preset, 0, 0, 1, 2)

        self._custom_date_widgets: list[QWidget] = []
        for row, (text, edit) in enumerate(((_("From:"), self.start_date), (_("To:"), self.end_date)), start=1):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd MMM yyyy")
            calendar = edit.calendarWidget()
            if calendar is not None:
                self._stretch_calendar_cells(calendar)
            label = QLabel(text)
            table.addWidget(label, row, 0)
            table.addWidget(edit, row, 1)
            self._custom_date_widgets.extend((label, edit))

        self.date_preset.currentIndexChanged.connect(self._date_preset_chosen)
        self.start_date.dateChanged.connect(self._start_date_changed)
        self.end_date.dateChanged.connect(self._end_date_changed)
        table.setColumnStretch(1, 1)
        self._sync_date_preset()

    def _now(self) -> datetime:
        """The current local time; a seam for tests."""
        return datetime.now()

    def _date_preset_chosen(self, _index: int) -> None:
        """Set both dates from the chosen preset, or show the fields for Custom."""
        preset = self.date_preset.currentData()
        if preset == dp.CUSTOM:
            # From All history, start on this month rather than on 1970.
            if self._date_range() == (dp.ALL_HISTORY_START, dp.ALL_HISTORY_END):
                self._set_date_range(*dp.custom_start_range(self._now(), self.day_start))
        else:
            bounds = dp.preset_range(preset, self._now(), self.day_start)
            if bounds is not None:
                self._set_date_range(*bounds)
        self._show_custom_dates(preset == dp.CUSTOM)

    def _start_date_changed(self, new_date: QDate) -> None:
        """A From after To moves To with it: the range is never inverted, so never queried so."""
        if self._syncing_dates:
            return
        if new_date > self.end_date.date():
            self._set_date_range(new_date.toPython(), new_date.toPython())
        self._sync_date_preset()

    def _end_date_changed(self, new_date: QDate) -> None:
        """A To before From moves From with it."""
        if self._syncing_dates:
            return
        if new_date < self.start_date.date():
            self._set_date_range(new_date.toPython(), new_date.toPython())
        self._sync_date_preset()

    def _refresh_relative_preset(self) -> None:
        """Recompute the dates of the selected preset for the current poker day."""
        selector = getattr(self, "date_preset", None)
        if selector is None:
            return
        preset = selector.currentData()
        if preset in (dp.ALL_HISTORY, dp.CUSTOM):
            return
        bounds = dp.preset_range(preset, self._now(), self.day_start)
        if bounds is not None and bounds != self._date_range():
            self._set_date_range(*bounds)

    def _date_range(self) -> tuple[date, date]:
        return self.start_date.date().toPython(), self.end_date.date().toPython()

    def _set_date_range(self, start: date, end: date) -> None:
        self._syncing_dates = True
        try:
            self.start_date.setDate(QDate(start.year, start.month, start.day))
            self.end_date.setDate(QDate(end.year, end.month, end.day))
        finally:
            self._syncing_dates = False

    def _sync_date_preset(self) -> None:
        """Show the preset the dates now match, when they were set from outside.

        Custom stays Custom while the user edits its dates (unless they go back to
        the All history bounds); a preset whose dates no longer match it -- the
        Results Calendar's "This year" setting a whole year -- becomes the preset
        they match, else Custom with its fields shown.
        """
        selector = getattr(self, "date_preset", None)
        if selector is None:
            return
        start, end = self._date_range()
        current = selector.currentData()
        if current == dp.CUSTOM and (start, end) != (dp.ALL_HISTORY_START, dp.ALL_HISTORY_END):
            preset = dp.CUSTOM
        else:
            preset = dp.matching_preset(start, end, self._now(), self.day_start)
        if preset != current:
            selector.blockSignals(True)
            try:
                selector.setCurrentIndex(selector.findData(preset))
            finally:
                selector.blockSignals(False)
        self._show_custom_dates(preset == dp.CUSTOM)

    def _show_custom_dates(self, shown: bool) -> None:
        for widget in getattr(self, "_custom_date_widgets", []):
            widget.setVisible(shown)

    def get_limits_where_clause(self, limits: list[str]) -> str:
        """The SQL predicate for the checked stake boxes; none checked selects no hands."""
        # Every type found is read: a checked box must never be a no-op (#972).
        # The parser only lets two letters and a number through to the SQL.
        # A None big blind (#1311) is the unknown-stakes box: it selects the
        # NULL-bigBlind gametypes, which a plain `= NULL` comparison never would.
        blinds_by_type: dict[str, list[int | None]] = {}
        for limit_type, big_blind in parse_stake_keys(limits):
            blinds_by_type.setdefault(limit_type, []).append(big_blind)
        clauses = []
        for limit_type, big_blinds in blinds_by_type.items():
            known = [b for b in big_blinds if b is not None]
            if any(b is None for b in big_blinds):
                null_test = "gt.bigBlind IS NULL"
                if known:
                    clauses.append(
                        f"(gt.limitType = '{limit_type}' and (gt.bigBlind in ({','.join(map(str, known))}) or {null_test}))",
                    )
                else:
                    clauses.append(f"(gt.limitType = '{limit_type}' and {null_test})")
            else:
                clauses.append(
                    "(gt.limitType = '{}' and gt.bigBlind in ({}))".format(limit_type, ",".join(map(str, known))),
                )
        return "AND ( " + (" or ".join(clauses) or "gt.bigBlind in (-1)") + " )"

    def replace_placeholders_with_filter_values(self, query: str) -> str:
        """Replace query placeholders with actual filter values."""
        if "<game_test>" in query:
            games = self.getGames()
            gametest = f"AND gt.category IN {str(tuple(games)).replace(',)', ')')}" if games else ""
            usetype = self.display.get("UseType")
            if usetype:
                gametest += f" AND gt.type = '{usetype}'"
            query = query.replace("<game_test>", gametest)

        if "<limit_test>" in query:
            limits = self.getLimits()
            limittest = self.get_limits_where_clause(limits) if limits else ""
            query = query.replace("<limit_test>", limittest)

        if "<player_test>" in query:
            profile = self.get_selected_hero_profile()
            if profile is not None and hasattr(self.db, "get_hero_player_ids"):
                # The profile's players on the sites still checked, as the reports read
                # them (#434); every one of them when no site is.
                hero_ids = [pid for _site, pid in self.get_selected_players()]
                if self._hero_selection()[0] != ALL_ROOMS:
                    hero_ids = hero_ids or self.db.get_hero_player_ids(profile=profile)
            else:
                heroes = self.getHeroes()
                hero_ids = self.get_hero_ids(heroes) if heroes else []
            if hero_ids:
                player_test = f"AND hp.playerId IN ({','.join(map(str, hero_ids))})"
            elif self._hero_selection()[0] == ALL_ROOMS:
                player_test = "AND 1=0"
            else:
                player_test = ""
            query = query.replace("<player_test>", player_test)

        if "<position_test>" in query:
            positions = self.getPositions()
            if positions:
                formatted_positions = [f"'{position}'" for position in positions]
                positiontest = f"AND hp.position IN ({','.join(formatted_positions)})"
            else:
                positiontest = ""
            query = query.replace("<position_test>", positiontest)

        return query

    def get_hero_ids(self, heroes: dict[str, str]) -> list[int]:
        """Get hero IDs for the selected site(s).

        All hero aliases configured for a site (nickname changes, multiple
        accounts) are aggregated so reports cover the player's whole history on
        that room. Falls back to exact name resolution if alias resolution
        yields nothing (e.g. the hero hasn't been imported yet).
        """
        hero_ids: list[int] = []
        seen: set[int] = set()
        resolver = getattr(self.db, "get_hero_player_ids", None)
        if callable(resolver):
            for site in (site for site, hero in heroes.items() if self._resolves_by_alias(site, hero)):
                for pid in resolver(site):
                    if pid not in seen:
                        seen.add(pid)
                        hero_ids.append(int(pid))

        if not hero_ids:
            for site, hero in heroes.items():
                result = self.db.get_player_id(self.conf, site, hero)
                if result is not None and int(result) not in seen:
                    seen.add(int(result))
                    hero_ids.append(int(result))
        return hero_ids

    def _resolves_by_alias(self, site: str, hero: str) -> bool:
        """Whether *hero* on *site* stands for every hero alias configured there.

        A configured room: always -- each of its aliases is the same hero. A data source
        (PHH): only when the player selected is one of its configured hero aliases
        (#423). Any other of its players is read by name: its hero-flagged players are
        each file's own ``_hero``, not the player selected.
        """
        if site in self.conf.get_supported_sites():
            return True
        is_source = getattr(self.conf, "is_data_source", None)
        return bool(callable(is_source) and is_source(site) and hero in self.conf.get_hero_aliases(site))

    @staticmethod
    def _stretch_calendar_cells(cal: QCalendarWidget) -> None:
        """Make the day grid fill the widget instead of eliding its labels.

        QCalendarWidget sizes the grid from the font metrics it has when it is
        built. The dialog then inherits this widget's stylesheet, which changes
        the font afterwards, and the columns are never recomputed: every day
        number and weekday name was elided to "...". Stretching both header
        sections makes the cells follow the widget width whatever the font.
        """
        view = cal.findChild(QTableView)
        if view is None:
            return
        view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        view.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

    def __seats_changed(self, _value: int, which: str) -> None:
        """Handle seats value change."""
        seats_from = self.sbSeats["from"].value()
        seats_to = self.sbSeats["to"].value()
        if seats_from > seats_to:
            if which == "from":
                self.sbSeats["to"].setValue(seats_from)
            else:
                self.sbSeats["from"].setValue(seats_to)

    def setGames(self, games: list[str]) -> None:
        """Set games filter."""
        self.games = games

    def end_read_transaction(self) -> None:
        """Close the transaction the filter queries opened.

        Every query here is a read, but a read still opens a transaction, and a
        transaction nobody ends keeps the connection in ``idle in transaction``
        for as long as the tab exists. One per tab, each holding ACCESS SHARE on
        Gametypes, Hands, HandsPlayers, Players and Sites: autovacuum stops
        being able to reclaim dead rows on the two tables that grow, and
        anything wanting a stronger lock waits behind it -- which is how a
        schema migration came to hang the GUI in #249.

        ``Database.rollback`` defers while an explicit transaction block is
        open, so this cannot cut one short.
        """
        self.db.rollback()

    def _reload_presets(self) -> None:
        """Refill the preset selector for what this report offers now (#1090).

        The shipped presets are resolved against the values the sidebar offers, so the
        list has to be read again whenever those change: the frames are filled in
        :meth:`make_filter` and the hero cascade narrows them afterwards, here and on
        every later hero or profile change.
        """
        presets = getattr(self, "preset_bar", None)
        if presets is not None:
            presets.reload(presets.combo.currentData())

    def update_filters_for_hero(self) -> None:
        """Update all filters when hero selection changes."""
        if self.heroList and self.heroList.count() > 0:
            # The item's data, not its label: a player's name is an arbitrary string, and
            # "Alice on Call on PHH" is not a two-part "name on site" text. getHeroes()
            # reads the same tuple.
            data = self.heroList.currentData()
            if isinstance(data, tuple) and len(data) == 3 and data[0] == "site_alias":
                _kind, selected_site, selected_hero = data
                self.update_sites_for_hero(selected_hero, selected_site)
                self.update_games_for_hero(selected_hero, selected_site)
                self.update_limits_for_hero(selected_hero, selected_site)
                self.update_positions_for_hero(selected_hero, selected_site)
                self.update_currencies_for_hero(selected_hero, selected_site)
                self.update_tourney_filters_for_hero(selected_hero, selected_site)
            elif (profile := self.get_selected_hero_profile()) is not None:
                self.update_sites_for_profile(profile)
        self._reload_presets()  # what the game and stake lists offer decides the shipped list
        # Reached on every hero change too, not just the first: the six updates
        # above each run their own queries, so the transaction reopens each time.
        self.end_read_transaction()

    def update_sites_for_hero(self, _hero: str, site: str) -> None:
        """Update sites filter for selected hero and site."""
        # Prefer the hero's own site checkbox when it exists. Prefix matching is
        # only a fallback for when the hero plays a skin that has no checkbox of
        # its own (e.g. data under "PokerStars.FR" but only "PokerStars" enabled).
        # Without the exact-match shortcut, selecting "koko_sat on PokerStars.FR"
        # matched the "PokerStars" checkbox first (".FR" startswith "PokerStars"),
        # checking the wrong site so getSites() no longer matched the hero's key.
        if site in self.cbSites:
            parent_site = site
        else:
            parent_site = site
            norm_s = site.lower().replace(" ", "").replace(".", "").replace("-", "")
            for s in self.cbSites:
                norm_parent = s.lower().replace(" ", "").replace(".", "").replace("-", "")
                if norm_s.startswith(norm_parent) or norm_parent.startswith(norm_s):
                    parent_site = s
                    break

        for s, checkbox in self.cbSites.items():
            is_match = s == parent_site
            checkbox.setChecked(is_match)
            checkbox.setEnabled(is_match)
            # Hide the whole row (site icon + checkbox), not just the checkbox —
            # otherwise the icons of inactive rooms keep showing. The checkbox is
            # parented to the row QWidget built in fillSitesFrame.
            (checkbox.parentWidget() or checkbox).setVisible(is_match)

    def update_sites_for_profile(self, profile: Any) -> None:
        """Offer exactly the sites a hero profile links, and every value of the other filters (#434).

        A room alias selected before leaves only its own site checked, and only the
        games, stakes, positions, currencies and tournaments played there; a profile
        spans several rooms, and the reports read a profile's players on the sites
        checked, through every other filter.
        """
        linked = {offered for site in profile.sites() if (offered := self._offered_site(site)) is not None}
        for site, checkbox in self.cbSites.items():
            is_linked = site in linked
            checkbox.setChecked(is_linked)
            checkbox.setEnabled(is_linked)
            (checkbox.parentWidget() or checkbox).setVisible(is_linked)
        for checkboxes in (
            self.cbGames,
            self.cbLimits,
            self.cbPositions,
            self.cbTourney,
            self.cbTourneyCat,
            self.cbTourneyLim,
            self.cbTourneyBuyin,
        ):
            self._update_checkbox_set(checkboxes, set(checkboxes))
        # T$ is play money for tournaments, never a ring currency (update_currencies_for_hero).
        self._update_checkbox_set(
            self.cbCurrencies,
            {currency for currency in self.cbCurrencies if not (currency == "T$" and self.getType() == "ring")},
        )
        self.games = list(self.cbGames)

    def _player_ids_for(self, site: str, hero: str) -> list[int]:
        """The players a filter refresh reads for *hero* on *site*.

        A configured room: every alias of its hero (or its hero-flagged players). A data
        source (PHH): every configured hero alias when the player selected is one of them
        (#423), otherwise the player selected, by name -- its hero-flagged players are
        other files' heroes.
        """
        pids = self.db.get_hero_player_ids(site) if self._resolves_by_alias(site, hero) else []
        if not pids:
            pid = self.db.get_player_id(self.conf, site, hero)
            pids = [int(pid)] if pid is not None else []
        return pids

    def get_actual_site_id(self, site: str, hero: str) -> int:
        """Resolve the actual site ID for the hero, mapping site variants if needed."""
        player_id = self.db.get_player_id(self.conf, site, hero)
        if player_id is not None:
            actual_site_id = self.db.get_player_site_id(int(player_id))
            if actual_site_id is not None:
                return actual_site_id
        return self.siteid[site]

    def update_games_for_hero(self, hero: str, site: str) -> None:
        """Update games filter for selected hero and site."""
        site_id = self.get_actual_site_id(site, hero)
        usetype = self.display.get("UseType", "")
        log.debug("Game type for hero %s on site %s: %s", hero, site, usetype)

        pids = self._player_ids_for(site, hero)

        if pids:
            marks = ",".join(["?"] * len(pids))
            if usetype == "tour":
                query = f"""
                SELECT DISTINCT gt.category
                FROM GameTypes gt
                JOIN Hands h ON gt.id = h.gametypeId
                JOIN HandsPlayers hp ON h.id = hp.handId
                WHERE gt.siteId = ? AND hp.playerId IN ({marks}) AND gt.type = 'tour'
                """
            else:
                query = f"""
                SELECT DISTINCT gt.category
                FROM GameTypes gt
                JOIN Hands h ON gt.id = h.gametypeId
                JOIN HandsPlayers hp ON h.id = hp.handId
                WHERE gt.siteId = ? AND hp.playerId IN ({marks}) AND gt.type = 'ring'
                """
            ph = self.db.sql.query.get("placeholder", "%s")
            query = query.replace("?", ph)
            self.db_cursor.execute(query, tuple([site_id, *pids]))
        else:
            self.db_cursor.execute("SELECT 1 WHERE 1=2")

        games = [row[0] for row in self.db_cursor.fetchall()]
        log.debug("Available games for hero %s on site %s: %s", hero, site, games)

        for game, checkbox in self.cbGames.items():
            allowed = game in games
            checkbox.setChecked(allowed)
            checkbox.setEnabled(allowed)
            checkbox.setVisible(allowed)

        # update
        self.games = games

    def update_limits_for_hero(self, _hero: str, site: str) -> None:
        """Update limits filter for selected hero and site."""
        site_id = self.get_actual_site_id(site, _hero)
        query = self.sql.query["getCashLimits"].replace("%s", str(site_id))
        self.db_cursor.execute(query)
        limits = [f"{UNKNOWN_BIG_BLIND_KEY if row[2] is None else row[2]}{row[1]}" for row in self.db_cursor.fetchall()]
        for limit, checkbox in self.cbLimits.items():
            allowed = limit in limits
            checkbox.setChecked(allowed)
            checkbox.setEnabled(allowed)
            checkbox.setVisible(allowed)

    def update_positions_for_hero(self, hero: str, site: str) -> None:
        """Update positions filter for selected hero and site."""
        site_id = self.get_actual_site_id(site, hero)
        pids = self._player_ids_for(site, hero)

        if pids:
            marks = ",".join(["?"] * len(pids))
            # Filter by the actual site via Gametypes.siteId. The previous query used
            # "h.siteHandNo LIKE '{site_id}%'", but siteHandNo is the poker room's hand
            # number (e.g. 35839231732), not prefixed by the internal site_id. That
            # matched a random subset of hands, so the positions filter ended up
            # missing positions the hero actually played (e.g. 'B'), silently hiding
            # whole variants (Courchevel hands are all in the big blind).
            query = f"""
            SELECT DISTINCT hp.position
            FROM HandsPlayers hp
            JOIN Hands h ON hp.handId = h.id
            JOIN Gametypes gt ON h.gametypeId = gt.id
            WHERE hp.playerId IN ({marks}) AND gt.siteId = ?
            """
            ph = self.db.sql.query.get("placeholder", "%s")
            query = query.replace("?", ph)
            self.db_cursor.execute(query, tuple([*pids, site_id]))
        else:
            self.db_cursor.execute("SELECT 1 WHERE 1=2")
        positions = [str(row[0]) for row in self.db_cursor.fetchall()]
        for position, checkbox in self.cbPositions.items():
            allowed = position in positions
            checkbox.setChecked(allowed)
            checkbox.setEnabled(allowed)
            checkbox.setVisible(allowed)

    def getBuyIn(self) -> list[int]:
        """Get selected tournament buyins."""
        selected_buyins = []
        for value, checkbox in self.cbTourneyBuyin.items():
            if checkbox.isChecked() and value != "None":
                buyin, fee, _currency = parse_tourney_buyin_key(value)
                total = buyin + fee
                selected_buyins.append(total)
        return selected_buyins

    def update_tourney_filters_for_hero(self, hero: str, site: str) -> None:
        """Update tournament filters for the selected hero and site."""
        if not (self.cbTourneyCat or self.cbTourneyLim or self.cbTourneyBuyin or self.cbTourney):
            return

        site_id = self.get_actual_site_id(site, hero)
        pids = self._player_ids_for(site, hero)
        if not pids:
            return

        marks = ",".join(["?"] * len(pids))
        query = f"""
            SELECT DISTINCT t.tourneyName, tt.category, tt.limitType, tt.buyin, tt.fee, tt.currency
            FROM TourneysPlayers tp
            JOIN Tourneys t ON t.id = tp.tourneyId
            JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId
            WHERE tp.playerId IN ({marks})
              AND tt.siteId = ?
            """
        ph = self.db.sql.query.get("placeholder", "%s")
        query = query.replace("?", ph)
        self.db_cursor.execute(
            query,
            tuple([*pids, site_id]),
        )
        rows = self.db_cursor.fetchall()
        names = {row[0] for row in rows}
        categories = {row[1] for row in rows}
        limits = {row[2] for row in rows}
        buyins = {
            tourney_buyin_key(row[3], row[4], row[5]) for row in rows if row[3] is not None and row[4] is not None
        }

        self._update_checkbox_set(self.cbTourney, names)
        self._update_checkbox_set(self.cbTourneyCat, categories)
        self._update_checkbox_set(self.cbTourneyLim, limits)
        self._update_checkbox_set(self.cbTourneyBuyin, buyins)

    def _update_checkbox_set(self, checkboxes: dict[Any, QCheckBox], allowed_values: set[Any]) -> None:
        if not checkboxes:
            return
        for value, checkbox in checkboxes.items():
            enabled = value in allowed_values
            checkbox.setChecked(enabled)
            checkbox.setEnabled(enabled)
            # Hide values the hero never played in this room rather than leaving
            # them greyed out — otherwise every buy-in/category in the database
            # clutters the list for a single player/site.
            checkbox.setVisible(enabled)

    def update_currencies_for_hero(self, hero: str, site: str) -> None:
        """Update currencies filter for selected hero and site."""
        site_id = self.get_actual_site_id(site, hero)
        # debug
        log.debug("executed request for %s on %s (site_id: %s)", hero, site, site_id)
        pids = self._player_ids_for(site, hero)

        if pids:
            marks = ",".join(["?"] * len(pids))
            query = f"""
            SELECT DISTINCT gt.currency
            FROM GameTypes gt
            JOIN Hands h ON gt.id = h.gametypeId
            JOIN HandsPlayers hp ON h.id = hp.handId
            WHERE gt.siteId = ? AND hp.playerId IN ({marks})
            """
            ph = self.db.sql.query.get("placeholder", "%s")
            query = query.replace("?", ph)
            self.db_cursor.execute(query, tuple([site_id, *pids]))
        else:
            self.db_cursor.execute("SELECT 1 WHERE 1=2")
        currencies = [row[0] for row in self.db_cursor.fetchall()]
        # debug
        log.debug("currencies found for %s on %s: %s", hero, site, currencies)

        for currency, checkbox in self.cbCurrencies.items():
            allowed = currency in currencies
            # manage tour 'T$' on 'ring'
            if currency == "T$" and self.getType() == "ring":
                allowed = False
            checkbox.setChecked(allowed)
            checkbox.setEnabled(allowed)
            checkbox.setVisible(allowed)
            # debug
            log.debug(
                "Devise %s - Checked: %s, Activated: %s on %s",
                currency,
                checkbox.isChecked(),
                checkbox.isEnabled(),
                site,
            )


if __name__ == "__main__":
    config = Configuration.Config(file="HUD_config.test.xml")
    db = Database.Database(config)

    qdict = SQL.Sql(db_server="sqlite")

    filters_display = {
        "Heroes": False,
        "Sites": False,
        "Games": False,
        "Cards": True,
        "Currencies": True,
        "Limits": True,
        "LimitSep": False,
        "LimitType": False,
        "Type": False,
        "UseType": "ring",
        "Seats": False,
        "SeatSep": False,
        "Dates": False,
        "GraphOps": False,
        "Groups": False,
        "Button1": False,
        "Button2": False,
    }

    from PySide6.QtWidgets import QApplication, QMainWindow

    app = QApplication([])
    i = Filters(db, display=filters_display)
    main_window = QMainWindow()
    main_window.setCentralWidget(i)
    main_window.show()
    app.exec()
