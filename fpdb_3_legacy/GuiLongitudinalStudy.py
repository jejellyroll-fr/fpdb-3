# The module name follows the repo's Gui* CamelCase convention (GuiReplayer,
# GuiStudyExplorer, GuiStudyDashboard -- every Study Explorer page) and
# fpdb.pyw loads the panel by this name through its tab opener.
# pylint: disable=invalid-name
"""Longitudinal study panel, reached from the Study Explorer (#1062, UI tranche).

Read-only and local: the panel only calls the longitudinal modules
(:mod:`research_longitudinal`, :mod:`research_longitudinal_series`,
:mod:`research_longitudinal_export`, :mod:`research_longitudinal_paired`) --
it owns no analytics, opens no network, and writes only where the user
chooses. The PairedConsent checkbox only plants the grant; the module gate
remains the authority, and a refusal is shown in the status line rather than
hidden.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final

from PySide6.QtCore import QDate, QDateTime, QRectF, Qt, QTime
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency, format_number
from fpdb_3_legacy.longitudinal_curve_widget import PairedCurveWidget
from fpdb_3_legacy.longitudinal_intervals import LongitudinalIntervals
from fpdb_3_legacy.longitudinal_summary import LongitudinalSummary
from fpdb_3_legacy.research_longitudinal import Window, WindowReport, _report_from_rows, read_series
from fpdb_3_legacy.research_longitudinal_export import export_longitudinal_study
from fpdb_3_legacy.research_longitudinal_paired import (
    PairedComparison,
    PairedConsent,
    compare_paired_with_series,
    export_paired,
)
from fpdb_3_legacy.research_longitudinal_selection import PlayerChoice, player_choices
from fpdb_3_legacy.research_longitudinal_series import SessionQuote, session_quotes, stake_transitions
from fpdb_3_legacy.ring_stats.styles import get_theme_palette

#: Candle colours, conventional and readable on both dark and light bases.
UP_COLOR: Final = "#2e9e5b"
DOWN_COLOR: Final = "#c0504d"

#: Chart margins: left, right, top, bottom, in pixels.
CHART_MARGINS: Final = (52, 14, 18, 30)

#: Unchecked date controls start at the current day.
DEFAULT_START: Final = QDateTime(QDate.currentDate(), QTime(0, 0))
DEFAULT_END: Final = DEFAULT_START.addDays(1)

#: The report rows, in display order: (key, label).
REPORT_ROWS: Final = (
    ("hands", "Hands"),
    ("sessions", "Sessions"),
    ("days", "Distinct days"),
    ("profit", "Realized profit"),
    ("bb_per_100", "Realized bb/100"),
    ("ev", "All-in adjusted EV"),
    ("uncertainty", "Uncertainty"),
    ("drawdown", "Max drawdown"),
    ("rake", "Rake"),
    ("rewards", "Rewards / rakeback"),
)


def _fmt(value: float | None, digits: int = 2, suffix: str = "") -> str:
    """One number for a label; a withheld or absent figure reads as a dash."""
    return "—" if value is None else f"{value:.{digits}f}{suffix}"


def _money(minor: float | None, currency: str | None, *, show_plus: bool = False) -> str:
    """Minor units converted for display, the Session Viewer's own conversion.

    A withheld figure reads as a dash; a figure whose currency is unknown
    keeps its minor units with an explicit label rather than guessing one.
    """
    if minor is None:
        return "—"
    if currency is None:
        return f"{_fmt(minor, 0)} (minor units)"
    return format_currency(minor / 100, currency, show_plus=show_plus)


@dataclass(frozen=True)
class CandleGeometry:
    """One candle's paint geometry, computed without rendering.

    Kept pure so the offscreen tests can assert the chart's layout without
    depending on paint timing: body rectangle, wick extremes, and whether the
    session closed above its open.
    """

    body: QRectF
    wick_top: float
    wick_bottom: float
    rising: bool


class QuotesChartWidget(QWidget):
    """Read-only native Qt candlestick chart of a window's session quotes.

    Pure QPainter rather than a plot library: the geometry is computed in
    :meth:`candle_geometry` without rendering, so the offscreen tests assert
    the layout exactly, and ``grab()`` proves the paint path runs offscreen.
    Sessions without bb figures carry null candles and are skipped, as in the
    export.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._quotes: tuple[SessionQuote, ...] = ()
        self.setMinimumHeight(220)

    def set_quotes(self, quotes: Sequence[SessionQuote]) -> None:
        self._quotes = tuple(quotes)
        self.update()

    def clear(self) -> None:
        self.set_quotes(())

    def _plot_rect(self) -> QRectF:
        left, right, top, bottom = CHART_MARGINS
        return QRectF(left, top, max(1.0, self.width() - left - right), max(1.0, self.height() - top - bottom))

    def _value_range(self) -> tuple[float, float]:
        values = [0.0]
        for quote in self._quotes:
            for figure in (quote.open_bb, quote.high_bb, quote.low_bb, quote.close_bb):
                if figure is not None:
                    values.append(figure)
        low, high = min(values), max(values)
        if high - low < 1e-9:
            high = low + 1.0
        return low, high

    def _y(self, value: float, low: float, high: float, rect: QRectF) -> float:
        return rect.top() + (high - value) / (high - low) * rect.height()

    def candle_geometry(self) -> list[CandleGeometry]:
        """The candles' geometry in widget coordinates, in session order."""
        rect = self._plot_rect()
        low, high = self._value_range()
        drawable = [quote for quote in self._quotes if quote.open_bb is not None and quote.close_bb is not None]
        if not drawable:
            return []
        slot = rect.width() / len(drawable)
        geometry: list[CandleGeometry] = []
        for index, quote in enumerate(drawable):
            geometry.append(self._candle(index, quote, slot, rect, low, high))
        return geometry

    def _candle(
        self, index: int, quote: SessionQuote, slot: float, rect: QRectF, low: float, high: float
    ) -> CandleGeometry:
        open_bb = quote.open_bb if quote.open_bb is not None else 0.0
        close_bb = quote.close_bb if quote.close_bb is not None else open_bb
        high_bb = quote.high_bb if quote.high_bb is not None else max(open_bb, close_bb)
        low_bb = quote.low_bb if quote.low_bb is not None else min(open_bb, close_bb)
        body_top = self._y(max(open_bb, close_bb), low, high, rect)
        body_bottom = self._y(min(open_bb, close_bb), low, high, rect)
        body = QRectF(rect.left() + index * slot + slot * 0.2, body_top, slot * 0.6, max(1.0, body_bottom - body_top))
        return CandleGeometry(
            body=body,
            wick_top=self._y(high_bb, low, high, rect),
            wick_bottom=self._y(low_bb, low, high, rect),
            rising=close_bb >= open_bb,
        )

    def paintEvent(self, event) -> None:  # noqa: N802  # pylint: disable=unused-argument  # Qt override
        painter = QPainter(self)
        palette = get_theme_palette()
        rect = self._plot_rect()
        low, high = self._value_range()
        painter.fillRect(self.rect(), QColor(palette.get("base", "#1b2026")))
        self._paint_grid(painter, palette, rect, low, high)
        self._paint_candles(painter)
        if not self.candle_geometry():
            painter.setPen(QColor(palette.get("muted_text", "#a0aec0")))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No session quotes in this window")
        painter.end()

    def _paint_grid(self, painter: QPainter, palette: dict[str, str], rect: QRectF, low: float, high: float) -> None:
        pen = QPen(QColor(palette.get("grid", "#4a5568")))
        pen.setStyle(Qt.PenStyle.DotLine)
        painter.setPen(pen)
        for fraction in (0.0, 0.5, 1.0):
            y = rect.top() + fraction * rect.height()
            painter.drawLine(rect.left(), y, rect.right(), y)
        painter.setPen(QColor(palette.get("muted_text", "#a0aec0")))
        painter.drawText(4, rect.top() + 12, f"{high:.1f}")
        painter.drawText(4, rect.bottom() - 4, f"{low:.1f}")
        if low < 0.0 < high:
            painter.setPen(QPen(QColor(palette.get("border", "#4a5568")), 1.0))
            zero = self._y(0.0, low, high, rect)
            painter.drawLine(rect.left(), zero, rect.right(), zero)

    def _paint_candles(self, painter: QPainter) -> None:
        for candle in self.candle_geometry():
            color = QColor(UP_COLOR if candle.rising else DOWN_COLOR)
            painter.setPen(QPen(color, 1.5))
            center_x = candle.body.center().x()
            painter.drawLine(center_x, candle.wick_top, center_x, candle.wick_bottom)
            painter.setBrush(color)
            painter.drawRect(candle.body)


WindowDraft = tuple[bool, QDateTime, QDateTime, bool, int, bool]


def _month_bounds(month: date, offset: int = 0) -> tuple[date, date]:
    """Return inclusive dates for a month relative to the supplied date."""
    index = month.year * 12 + month.month - 1 + offset
    year, month_index = divmod(index, 12)
    next_year, next_month = divmod(index + 1, 12)
    return date(year, month_index + 1, 1), date(next_year, next_month + 1, 1) - timedelta(days=1)


class WindowEditor(QWidget):
    """Calendar bounds or a hand count -- the :class:`Window` contract as controls.

    Both are optional: with neither checked the editor builds the whole-history
    window. Invalid combinations (start not before end) raise from
    :class:`Window` itself, and the panel shows the refusal in its status line.
    """

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        group = QGroupBox(title)
        form = QFormLayout(group)
        self.calendar_checkbox = QCheckBox("Calendar bounds")
        self.start_edit = QDateTimeEdit(DEFAULT_START)
        self.start_edit.setCalendarPopup(True)
        self.end_edit = QDateTimeEdit(DEFAULT_END)
        self.end_edit.setCalendarPopup(True)
        self.inclusive_checkbox = QCheckBox(_("Include the entire end date"))
        self.hands_checkbox = QCheckBox("Limit to the last N hands")
        self.hands_spin = QSpinBox()
        self.hands_spin.setRange(1, 1_000_000)
        self.hands_spin.setValue(100)
        form.addRow(self.calendar_checkbox)
        form.addRow(_("From"), self.start_edit)
        self.end_label = QLabel(_("Strictly before"))
        form.addRow(self.end_label, self.end_edit)
        form.addRow(self.inclusive_checkbox)
        form.addRow(self.hands_checkbox)
        form.addRow("Hands", self.hands_spin)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(group)
        self.calendar_checkbox.toggled.connect(self._on_calendar_toggled)
        self.hands_checkbox.toggled.connect(self._on_hands_toggled)
        self.inclusive_checkbox.toggled.connect(self._on_inclusive_toggled)
        self._on_calendar_toggled(False)
        self._on_hands_toggled(False)

    def _on_inclusive_toggled(self, checked: bool) -> None:
        self.end_label.setText(_("Through date") if checked else _("Strictly before"))
        for edit in (self.start_edit, self.end_edit):
            edit.setDisplayFormat("yyyy-MM-dd" if checked else "yyyy-MM-dd HH:mm:ss")

    def set_calendar_dates(self, start: date, end: date) -> None:
        """Set inclusive local calendar dates without changing the hand limit."""
        self.inclusive_checkbox.setChecked(True)
        self.start_edit.setDate(QDate(start.year, start.month, start.day))
        self.end_edit.setDate(QDate(end.year, end.month, end.day))
        self.calendar_checkbox.setChecked(True)

    def _on_calendar_toggled(self, checked: bool) -> None:
        self.start_edit.setEnabled(checked)
        self.end_edit.setEnabled(checked)
        self.inclusive_checkbox.setEnabled(checked)
        if checked and self.inclusive_checkbox.isChecked():
            if self.start_edit.date() > self.end_edit.date():
                self.end_edit.setDate(self.start_edit.date())
        elif checked and self.start_edit.dateTime() >= self.end_edit.dateTime():
            self.end_edit.setDateTime(self.start_edit.dateTime().addDays(1))

    def _on_hands_toggled(self, checked: bool) -> None:
        self.hands_spin.setEnabled(checked)

    def window(self) -> Window:
        """The window these controls describe; :class:`Window` validates it."""
        start = end = None
        if self.calendar_checkbox.isChecked():
            if self.inclusive_checkbox.isChecked():
                start = datetime.combine(self.start_edit.date().toPython(), time.min)
                end = datetime.combine(self.end_edit.date().toPython() + timedelta(days=1), time.min)
            else:
                start = self.start_edit.dateTime().toPython()
                end = self.end_edit.dateTime().toPython()
        count = self.hands_spin.value() if self.hands_checkbox.isChecked() else None
        return Window(start=start, end=end, hand_count=count)

    def selection(self) -> WindowDraft:
        """Keep the draft controls, including currently unchecked values, for cancel."""
        return (self.calendar_checkbox.isChecked(), self.start_edit.dateTime(), self.end_edit.dateTime(),
                self.hands_checkbox.isChecked(), self.hands_spin.value(), self.inclusive_checkbox.isChecked())

    def restore(self, selection: WindowDraft) -> None:
        calendar, start, end, limited, count, inclusive = selection
        self.inclusive_checkbox.setChecked(inclusive)
        self.start_edit.setDateTime(start)
        self.end_edit.setDateTime(end)
        self.calendar_checkbox.setChecked(calendar)
        self.hands_checkbox.setChecked(limited)
        self.hands_spin.setValue(count)

    def watch(self, callback) -> None:
        self.calendar_checkbox.toggled.connect(callback)
        self.start_edit.dateTimeChanged.connect(callback)
        self.end_edit.dateTimeChanged.connect(callback)
        self.hands_checkbox.toggled.connect(callback)
        self.hands_spin.valueChanged.connect(callback)
        self.inclusive_checkbox.toggled.connect(callback)


class GuiLongitudinalStudy(QWidget):  # pylint: disable=too-many-instance-attributes  # Qt page: one widget per control
    """The longitudinal study panel: windows, report, series, export, paired.

    Every figure comes from the longitudinal modules; the panel only arranges
    controls and labels. Queries run synchronously on click -- the windows are
    bounded and the database is local -- and every refusal or error surfaces in
    a status line instead of a modal dialog, so the offscreen tests can assert
    it.
    """

    def __init__(self, config: Any, sql: Any, mainwin: Any, *, db: Any = None) -> None:
        super().__init__()
        self.conf = config
        self.sql = sql
        self.main_window = mainwin
        if db is None:
            from fpdb_3_legacy.Database import Database

            self.db = Database(config, sql=sql)
            self._owns_db = True
        else:
            self.db = db
            self._owns_db = False
        self._window_result: tuple[tuple[str, int | None], Window] | None = None
        self._window_selection: tuple[tuple[str, int | None], WindowDraft] | None = None
        self._paired_selection: tuple[tuple[str, int | None], WindowDraft, WindowDraft] | None = None
        self._window_revision = 0
        self._paired_revision = 0
        self._paired_applied = False
        self._closed = False
        self._build_ui()
        self.player_edit.textChanged.connect(self._player_changed)
        self.player_choice.currentIndexChanged.connect(self._selected_player_changed)
        self.study_mode.currentIndexChanged.connect(self._mode_changed)
        self.window_editor.watch(self._window_changed)
        self.before_editor.watch(self._paired_window_changed)
        self.after_editor.watch(self._paired_window_changed)
        self.consent_checkbox.toggled.connect(self._paired_changed)
        self.consent_statement.textChanged.connect(self._paired_changed)
        self._mode_changed()

    # -- construction -----------------------------------------------------

    def _build_ui(self) -> None:
        palette = get_theme_palette()
        # Keep labels on the same readable foreground as their group surface,
        # including themes whose material and Qt palettes differ.
        self.setStyleSheet(
            f"QGroupBox {{ background-color: {palette['panel']}; color: {palette['window_text']}; }}"
            f"QGroupBox QLabel, QGroupBox QCheckBox {{ color: {palette['window_text']}; }}"
        )
        outer = QVBoxLayout(self)
        scroll = self.study_scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.addWidget(self._build_header())
        layout.addWidget(self._build_window_zone())
        layout.addWidget(self._build_paired_zone())
        self.single_zones = (self._build_report_zone(), self._build_series_zone(), self._build_export_zone())
        for zone in self.single_zones:
            layout.addWidget(zone)
        layout.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        self.compute_button.clicked.connect(self._compute_study)
        self.cancel_button.clicked.connect(self._cancel_window)
        self.cancel_paired_button.clicked.connect(self._cancel_paired)
        self.export_button.clicked.connect(self._export_study)
        self.compare_button.clicked.connect(self._compare_paired)

    def _build_header(self) -> QWidget:
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Longitudinal study")
        title.setStyleSheet("font-size: 18px; font-weight: 600;")
        palette = get_theme_palette()
        note = QLabel(
            "Descriptive only -- no skill, coaching or move-up claims. Local data, post-session only. "
            "Every figure comes from the longitudinal modules."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {palette.get('muted_text', '#a0aec0')};")
        layout.addWidget(title)
        layout.addWidget(note)
        return block

    def _build_window_zone(self) -> QGroupBox:
        group = QGroupBox("Population and window")
        layout = QVBoxLayout(group)
        row = QHBoxLayout()
        self.player_edit = QLineEdit()
        self.player_edit.setPlaceholderText(_("Enter an exact player name"))
        row.addWidget(QLabel("Player"))
        row.addWidget(self.player_edit, 1)
        layout.addLayout(row)
        self.player_choice = QComboBox()
        self.player_choice.setAccessibleName(_("Player identity and room"))
        self.player_choice.addItem(_("Choose a player"))
        layout.addWidget(self.player_choice)
        self.coverage_label = QLabel(_("No player selected."))
        self.coverage_label.setWordWrap(True)
        layout.addWidget(self.coverage_label)
        self.study_mode = QComboBox()
        self.study_mode.addItem(_("Single period"))
        self.study_mode.addItem(_("Compare two periods"))
        layout.addWidget(self.study_mode)
        self.window_editor = WindowEditor("Window")
        layout.addWidget(self.window_editor)
        self.compute_button = QPushButton("Compute study")
        layout.addWidget(self.compute_button)
        self.cancel_button = QPushButton("Cancel window edits")
        self.cancel_button.setEnabled(False)
        layout.addWidget(self.cancel_button)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        return group

    def _build_report_zone(self) -> QGroupBox:
        group = QGroupBox("Window report")
        form = QFormLayout(group)
        self.report_values: dict[str, QLabel] = {}
        for key, label in REPORT_ROWS:
            value = QLabel("—")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label, value)
            self.report_values[key] = value
        self.exposure_table = QTableWidget(0, 4)
        self.exposure_table.setHorizontalHeaderLabels(["Big blind", "Hands", "Profit (bb)", "bb/100"])
        self.exposure_table.verticalHeader().setVisible(False)
        self.exposure_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        form.addRow("Stake exposure", self.exposure_table)
        self.notes_list = QListWidget()
        self.notes_list.setMaximumHeight(140)
        form.addRow("Notes", self.notes_list)
        return group

    def _build_series_zone(self) -> QGroupBox:
        group = QGroupBox("Series")
        layout = QVBoxLayout(group)
        layout.addWidget(QLabel("Dated stake transitions"))
        self.transitions_list = QListWidget()
        self.transitions_list.setMaximumHeight(110)
        layout.addWidget(self.transitions_list)
        layout.addWidget(QLabel("Session quotes (candles, bb)"))
        self.quotes_chart = QuotesChartWidget()
        layout.addWidget(self.quotes_chart)
        self.quotes_summary = QLabel("")
        self.quotes_summary.setWordWrap(True)
        layout.addWidget(self.quotes_summary)
        return group

    def _build_export_zone(self) -> QGroupBox:
        group = QGroupBox("Export")
        layout = QVBoxLayout(group)
        row = QHBoxLayout()
        self.export_button = QPushButton(_("Export single period…"))
        self.export_button.setEnabled(False)
        self.export_button.setToolTip("Write the versioned longitudinal export to a directory you choose.")
        row.addWidget(self.export_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.export_status = QLabel("")
        self.export_status.setWordWrap(True)
        layout.addWidget(self.export_status)
        return group

    def _add_paired_summary(self, layout: QVBoxLayout) -> None:
        self.paired_periods = QLabel("")
        self.paired_periods.setWordWrap(True)
        layout.addWidget(self.paired_periods)
        self.paired_summary = LongitudinalSummary()
        layout.addWidget(self.paired_summary)
        self.paired_intervals = LongitudinalIntervals()
        layout.addWidget(self.paired_intervals)
        self.paired_result_label = QLabel("—")
        self.paired_result_label.setWordWrap(True)
        self.paired_result_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.paired_result_label)
        self.paired_status_label = QLabel("")
        self.paired_status_label.setWordWrap(True)
        layout.addWidget(self.paired_status_label)
        self.paired_curves = PairedCurveWidget()
        layout.addWidget(self.paired_curves)

    def _build_paired_zone(self) -> QGroupBox:
        group = QGroupBox("Paired comparison (consent required)")
        self.paired_group = group
        layout = QVBoxLayout(group)
        self._add_paired_summary(layout)
        self.selection_toggle = QToolButton()
        self.selection_toggle.setText(_("Edit periods and consent"))
        self.selection_toggle.setCheckable(True)
        self.selection_toggle.setChecked(True)
        self.selection_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        layout.addWidget(self.selection_toggle)
        self.paired_controls = QWidget()
        controls = QVBoxLayout(self.paired_controls)
        controls.setContentsMargins(0, 0, 0, 0)
        self.selection_toggle.toggled.connect(self.paired_controls.setVisible)
        layout.addWidget(self.paired_controls)
        presets = QHBoxLayout()
        self.month_preset = QPushButton(_("Latest observed complete month and preceding month"))
        self.month_preset.clicked.connect(self._set_month_preset)
        presets.addWidget(self.month_preset)
        controls.addLayout(presets)
        row = QHBoxLayout()
        self.before_editor = WindowEditor("Before window")
        self.after_editor = WindowEditor("After window")
        row.addWidget(self.before_editor, 1)
        row.addWidget(self.after_editor, 1)
        controls.addLayout(row)
        self.consent_checkbox = QCheckBox("I consent to linking these two windows to one identity")
        controls.addWidget(self.consent_checkbox)
        self.consent_statement = QLineEdit()
        self.consent_statement.setPlaceholderText("Consent statement (recorded in the export)")
        controls.addWidget(self.consent_statement)
        self.compare_button = QPushButton("Compare paired")
        controls.addWidget(self.compare_button)
        self.cancel_paired_button = QPushButton(_("Cancel comparison selection edits"))
        self.cancel_paired_button.setEnabled(False)
        controls.addWidget(self.cancel_paired_button)
        self.paired_export_button = QPushButton(_("Export comparison…"))
        self.paired_export_button.setEnabled(False)
        self.paired_export_button.clicked.connect(self._export_paired)
        layout.addWidget(self.paired_export_button)
        self.paired_export_status = QLabel("")
        self.paired_export_status.setWordWrap(True)
        layout.addWidget(self.paired_export_status)
        layout.addWidget(QLabel("Comparison notes"))
        self.paired_notes_list = QListWidget()
        self.paired_notes_list.setMaximumHeight(110)
        layout.addWidget(self.paired_notes_list)
        return group

    # -- actions ----------------------------------------------------------

    def _mode_changed(self, *_args) -> None:
        paired = self.study_mode.currentIndex() == 1
        for widget in (self.window_editor, self.compute_button, self.cancel_button, self.status_label):
            widget.setVisible(not paired)
        self.paired_group.setVisible(paired)
        for zone in self.single_zones:
            zone.setVisible(not paired)
        if not paired:
            self.consent_checkbox.setChecked(False)
            self.consent_statement.clear()

    def _current_player(self) -> PlayerChoice:
        choice = self.player_choice.currentData()
        if not isinstance(choice, PlayerChoice):
            raise ValueError(_("No hands selected. Choose one identity and room."))
        return choice

    def _player_selection(self) -> tuple[str, int | None]:
        choice = self.player_choice.currentData()
        return self.player_edit.text().strip(), choice.player_id if isinstance(choice, PlayerChoice) else None

    def _restore_player(self, selection: tuple[str, int | None]) -> None:
        name, player_id = selection
        self.player_edit.setText(name)
        for index in range(self.player_choice.count()):
            choice = self.player_choice.itemData(index)
            if isinstance(choice, PlayerChoice) and choice.player_id == player_id:
                self.player_choice.setCurrentIndex(index)
                break

    def _refresh_players(self) -> None:
        self.player_choice.blockSignals(True)
        try:
            self.player_choice.clear()
            self.player_choice.addItem(_("Choose a player"))
            choices = player_choices(self.db, self.player_edit.text())
            for choice in choices:
                self.player_choice.addItem(f"{choice.name} · {choice.site} · #{choice.player_id}", choice)
            if len(choices) == 1:
                self.player_choice.setCurrentIndex(1)
        except Exception as error:  # show local lookup failures without selecting a stale identity
            message = _("Player lookup failed.")
            self.coverage_label.setText(f"{message} {error}")
            return
        finally:
            self.player_choice.blockSignals(False)
        self._show_player_coverage()

    def _show_player_coverage(self) -> None:
        choice = self.player_choice.currentData()
        if isinstance(choice, PlayerChoice) and choice.first and choice.last:
            label = _("Observed dates (UTC)")
            self.coverage_label.setText(f"{label} · {choice.first.date()} – {choice.last.date()}")
        elif isinstance(choice, PlayerChoice):
            self.coverage_label.setText(_("No observed dates for this player."))
        elif self.player_choice.count() > 2:
            self.coverage_label.setText(_("Several rooms match. Choose the intended identity."))
        else:
            self.coverage_label.setText(_("No player selected or no matching name."))

    def _set_month_preset(self) -> None:
        try:
            choice = self._current_player()
            if choice.last is None:
                raise ValueError(_("No observed dates are available for this player."))
            today = datetime.now(UTC).date()
            anchor = min(choice.last.date(), today)
            offset = -1 if (anchor.year, anchor.month) == (today.year, today.month) else 0
            before = _month_bounds(anchor, offset - 1)
            after = _month_bounds(anchor, offset)
            self.before_editor.set_calendar_dates(*before)
            self.after_editor.set_calendar_dates(*after)
            self.consent_checkbox.setChecked(False)
            self.paired_status_label.setText(_("Review both calendar periods and record consent before comparing."))
        except ValueError as error:
            self._show_error(self.paired_status_label, error)

    def _filters(self) -> dict[str, Any]:
        return {"player_id": [self._current_player().player_id]}

    def _identity(self) -> tuple[tuple[str, int | None], Window]:
        return self._player_selection(), self.window_editor.window()

    def _clear_window(self) -> None:
        self._window_result = None
        self.export_button.setEnabled(False)
        for value in self.report_values.values():
            value.setText("—")
        self.exposure_table.setRowCount(0)
        self.notes_list.clear()
        self.transitions_list.clear()
        self.quotes_chart.clear()
        self.quotes_summary.clear()
        self.export_status.clear()

    def _clear_paired(self) -> None:
        self._paired_applied = False
        self.paired_summary.clear_comparison()
        self.paired_intervals.clear_comparison()
        self.paired_curves.clear_comparison()
        self.paired_periods.clear()
        self.paired_export_button.setEnabled(False)
        self.paired_export_status.clear()
        self.paired_result_label.setText("—")
        self.paired_notes_list.clear()
        self.paired_status_label.clear()

    def _window_changed(self, *_args) -> None:
        self._window_revision += 1
        self._clear_window()
        self.status_label.setText(_("Window changed. Compute the study to show current results."))
        self.cancel_button.setEnabled(self._window_selection is not None)

    def _paired_changed(self, *_args) -> None:
        self._paired_revision += 1
        self._clear_paired()
        self.paired_status_label.setText(_("Comparison changed. Record consent and compare again to show results."))
        selection = (self._player_selection(), self.before_editor.selection(), self.after_editor.selection())
        self.cancel_paired_button.setEnabled(self._paired_selection is not None and selection != self._paired_selection)

    def _paired_window_changed(self, *_args) -> None:
        self.consent_checkbox.setChecked(False)
        self.consent_statement.clear()
        self._paired_changed()

    def _player_changed(self, *_args) -> None:
        self._refresh_players()
        self._selected_player_changed()

    def _selected_player_changed(self, *_args) -> None:
        self._show_player_coverage()
        self.consent_checkbox.setChecked(False)
        self.consent_statement.clear()
        self._window_changed()
        self._paired_changed()

    def _cancel_window(self) -> None:
        if self._window_selection is None or self._closed:
            return
        player, selection = self._window_selection
        self._restore_player(player)
        self.window_editor.restore(selection)
        self._compute_study()

    def _cancel_paired(self) -> None:
        if self._paired_selection is None or self._closed:
            return
        player, before, after = self._paired_selection
        self._restore_player(player)
        self.before_editor.restore(before)
        self.after_editor.restore(after)
        # Consent is never restored by cancelling selection edits.
        self.cancel_paired_button.setEnabled(False)

    def _consent(self) -> PairedConsent:
        """The checkbox only plants the grant; the module gate stays the authority."""
        return PairedConsent(granted=self.consent_checkbox.isChecked(), statement=self.consent_statement.text().strip())

    def _show_error(self, label: QLabel, error: Exception) -> None:
        guidance = _("Check the selection and try again.")
        label.setText(f"{guidance} {type(error).__name__}: {error}")

    def _compute_study(self) -> None:
        if self._closed:
            return
        self._window_revision += 1
        revision = self._window_revision
        self._clear_window()
        try:
            player, window = self._identity()
            rows = read_series(self.db, self._filters(), window)
            report = _report_from_rows(rows, window)
        except Exception as error:  # the status line carries the refusal
            if revision == self._window_revision and not self._closed:
                self._show_error(self.status_label, error)
            return
        if revision != self._window_revision or self._closed:
            return
        if not report.hands:
            self.status_label.setText(_("No hands match this window. Change the selection and compute again."))
            return
        self._render_report(report)
        self._render_series(rows)
        self._window_result = (player, window)
        self._window_selection = (player, self.window_editor.selection())
        self.export_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.status_label.setText(f"Study computed: {report.hands} hands in {report.sessions} sessions.")

    def _export_study(self) -> None:
        if self._closed or self._window_result is None:
            return
        identity, revision = self._window_result, self._window_revision
        try:
            if self._identity() != identity:
                return
            _, window = identity
            directory = QFileDialog.getExistingDirectory(self, "Export longitudinal study")
            if not directory or self._closed or revision != self._window_revision or self._identity() != identity:
                return
            export = export_longitudinal_study(self.db, self._filters(), window)
            if self._closed or revision != self._window_revision or self._identity() != identity:
                return
            paths = export.write(directory)
        except Exception as error:
            if not self._closed and revision == self._window_revision:
                self._show_error(self.export_status, error)
            return
        self.export_status.setText(f"Exported {len(paths)} files to {directory} — {export.hash}")

    def _compare_paired(self) -> None:
        if self._closed:
            return
        self._paired_revision += 1
        revision = self._paired_revision
        self._clear_paired()
        try:
            before, after = self.before_editor.window(), self.after_editor.window()
            if before.start is None or before.end is None or after.start is None or after.end is None:
                raise ValueError(_("Choose two bounded calendar periods."))
            if before.end > after.start:
                raise ValueError(_("The two periods must be ordered and must not overlap."))
            comparison, curves = compare_paired_with_series(
                self.db,
                self._filters(),
                before,
                after,
                consent=self._consent(),
            )
        except Exception as error:
            if revision == self._paired_revision and not self._closed:
                self._show_error(self.paired_status_label, error)
            return
        if revision != self._paired_revision or self._closed:
            return
        self._render_paired(comparison)
        self.paired_curves.show_comparison(
            curves, mixed_stakes=comparison.before.mixed_stakes or comparison.after.mixed_stakes,
        )
        self._paired_applied = True
        self.paired_export_button.setEnabled(True)
        self.selection_toggle.setChecked(False)
        self.study_scroll.verticalScrollBar().setValue(0)
        self._paired_selection = (
            self._player_selection(), self.before_editor.selection(), self.after_editor.selection()
        )
        self.cancel_paired_button.setEnabled(False)

    def _export_paired(self) -> None:
        if self._closed or not self._paired_applied:
            return
        revision = self._paired_revision
        try:
            filters = self._filters()
            before, after = self.before_editor.window(), self.after_editor.window()
            consent = self._consent()
            directory = QFileDialog.getExistingDirectory(self, _("Export comparison"))
            if not directory or self._closed or revision != self._paired_revision or not self._paired_applied:
                return
            export = export_paired(self.db, filters, before, after, consent=consent)
            if self._closed or revision != self._paired_revision or not self._paired_applied:
                return
            paths = export.write(directory)
        except Exception as error:
            if not self._closed and revision == self._paired_revision:
                self._show_error(self.paired_export_status, error)
            return
        self.paired_export_status.setText(f"Exported {len(paths)} files to {directory} — {export.hash}")

    # -- rendering --------------------------------------------------------

    def _render_report(self, report: WindowReport) -> None:
        self._render_summary(report)
        self._render_exposure(report)
        self._render_notes(report)

    def _render_summary(self, report: WindowReport) -> None:
        values = self.report_values
        values["hands"].setText(str(report.hands))
        values["sessions"].setText(str(report.sessions))
        values["days"].setText(str(report.distinct_days))
        profit = _money(report.profit_minor, report.currency, show_plus=True)
        values["profit"].setText(profit if report.profit_minor is not None else "withheld (multiple currencies)")
        values["bb_per_100"].setText(_fmt(report.bb_per_100, 2, " bb/100"))
        values["ev"].setText(self._ev_text(report))
        values["uncertainty"].setText(self._uncertainty_text(report))
        values["drawdown"].setText(
            f"{_money(report.max_drawdown_minor, report.currency)} · {_fmt(report.max_drawdown_bb, 2, ' bb')}"
        )
        if len(report.currencies) > 1:
            values["rake"].setText("withheld (multiple currencies)")
        else:
            values["rake"].setText(_money(report.rake_minor, report.currency))
        values["rewards"].setText(report.rewards_status)

    def _ev_text(self, report: WindowReport) -> str:
        ev = report.ev
        coverage = f"{ev.coverage:.0%}" if ev.coverage is not None else "—"
        return f"{ev.status} · coverage {coverage} · {_fmt(ev.ev_bb_per_100, 2, ' bb/100')}"

    def _uncertainty_text(self, report: WindowReport) -> str:
        uncertainty = report.uncertainty
        if uncertainty.low is None or uncertainty.high is None:
            return f"{uncertainty.status} · unit {uncertainty.unit} · {uncertainty.reason}"
        return (
            f"[{uncertainty.low}, {uncertainty.high}] bb/100 · unit {uncertainty.unit} · "
            f"{uncertainty.replicates} replicates · level {uncertainty.level:.0%}"
        )

    def _render_exposure(self, report: WindowReport) -> None:
        self.exposure_table.setRowCount(len(report.stake_exposure))
        for row, stake in enumerate(report.stake_exposure):
            values = (
                _money(stake.big_blind_minor, report.currency),
                str(stake.hands),
                _fmt(stake.profit_bb),
                _fmt(stake.bb_per_100),
            )
            for column, text in enumerate(values):
                self.exposure_table.setItem(row, column, QTableWidgetItem(text))

    def _render_notes(self, report: WindowReport) -> None:
        self.notes_list.clear()
        self.notes_list.addItems(list(report.notes))

    def _render_series(self, rows: Sequence[Any]) -> None:
        self._render_transitions(rows)
        self._render_quotes(rows)

    def _render_transitions(self, rows: Sequence[Any]) -> None:
        self.transitions_list.clear()
        events = stake_transitions(rows)
        for event in events:
            # Each side keeps its own currency: a currency change is a
            # transition too, and the ISO arrow stays when it happens.
            currency_note = (
                f" {event.from_currency}→{event.to_currency}" if event.from_currency != event.to_currency else ""
            )
            text = (
                f"{event.at.date().isoformat()} · {event.direction} · "
                f"{_money(event.from_big_blind_minor, event.from_currency)} → "
                f"{_money(event.to_big_blind_minor, event.to_currency)}{currency_note} "
                f"· {event.from_game}→{event.to_game}"
            )
            self.transitions_list.addItem(text)
        if not events:
            self.transitions_list.addItem("No stake, currency or game change in this window.")

    def _render_quotes(self, rows: Sequence[Any]) -> None:
        quotes = session_quotes(rows)
        self.quotes_chart.set_quotes(quotes)
        priced = sum(1 for quote in quotes if quote.close_bb is not None)
        self.quotes_summary.setText(f"{len(quotes)} sessions · {priced} with bb figures drawn · read-only chart")

    def _render_paired(self, comparison: PairedComparison) -> None:
        self.paired_periods.setText(
            f"A · {comparison.before.window}\nB · {comparison.after.window} · UTC"
        )
        self.paired_summary.show_comparison(comparison)
        self.paired_intervals.show_comparison(comparison)
        delta = comparison.delta_bb_per_100
        delta_text = _("Unavailable") if delta is None else f"{format_number(delta, 4, show_plus=True)} bb/100"
        interval = comparison.interval
        if interval.low is None or interval.high is None:
            interval_text = f"{interval.status} · {interval.reason}"
        else:
            interval_text = (
                f"[{format_number(interval.low, 4)}, {format_number(interval.high, 4)}] bb/100 · unit {interval.unit}"
            )
        self.paired_result_label.setText(f"Delta {delta_text} · interval {interval_text}")
        diagnostics = (
            f"hands {comparison.delta_hands:+d} · sessions {comparison.delta_sessions:+d} · "
            f"composition changed: {comparison.composition_changed}"
        )
        # The success message and the computed diagnostics share the status
        # line: the composition warning is part of the result, not noise to
        # overwrite, and the comparison's own notes stay visible below it.
        self.paired_status_label.setText(f"Computed under recorded consent. Descriptive only. {diagnostics}")
        if comparison.composition_changed:
            self.paired_status_label.setText(
                self.paired_status_label.text() + "\n" + _("Game or stake composition differs between periods.")
            )
        self.paired_notes_list.clear()
        self.paired_notes_list.addItems(list(comparison.notes))

    # -- lifecycle --------------------------------------------------------

    def close_owned_database(self) -> None:
        """Release the connection created for this tab."""
        self._closed = True
        self._window_revision += 1
        self._paired_revision += 1
        self._clear_window()
        self._clear_paired()
        if self._owns_db and self.db is not None:
            import contextlib

            with contextlib.suppress(Exception):
                self.db.disconnect()
            self._owns_db = False

    def closeEvent(self, event) -> None:  # noqa: N802  # Qt override
        self.close_owned_database()
        super().closeEvent(event)


__all__ = ["CandleGeometry", "GuiLongitudinalStudy", "QuotesChartWidget", "WindowEditor"]
