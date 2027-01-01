# Legacy Qt browser preserves its established module name and widget size.
# pylint: disable=invalid-name,too-many-lines
"""GuiResearchBrowser.py

The multidimensional research browser (issue #303), made usable by someone who
does not speak the analytics engine's vocabulary (issue #329).

Three panes -- filters, results, hands -- over the analytics query engine, with
saved presets and a drill-down into the matching hands.

The widget deliberately contains as little analytics as possible: it reads
``fpdb_3_legacy.research_browser`` (which is Qt-free and fully tested offscreen)
and renders what that model answers. Everything the user can express -- metric,
filters, groupings, presets -- is engine vocabulary, so a query built here
compiles through the same code path the CLI uses, and the SQL is parameterized
by construction.

#329 changed what the controls *look like*, not what they mean:

* every filter is labelled in poker language and offers the closed domain it
  has as a selector instead of a free-text token;
* booleans are tri-state -- *Any* is the default and compiles to no filter at
  all, so an untouched control can no longer silently mean "No" (#329's
  acceptance criterion, and the reason ``hero`` starts at *Any*);
* the breakdown is a structured add/remove control, not a comma-separated
  string, though the string form stays available with technical names and remains the
  single source the query is built from;
* the active question is stated in plain language before it runs;
* the first-open screen explains itself, offers example questions, and says so
  when the analytics tables need rebuilding.

Technical vocabulary keeps the full engine vocabulary -- internal filter names, the free
text Group by field, raw metric names -- so simplifying the default flow never
removes power.

Threading follows the ring-stats pattern: queries run on a worker QThread,
never on the Qt event loop. Every query carries a serial number; a finished
query whose serial is no longer current is dropped instead of overwriting a
newer result -- the stale-result race the issue names. Cancellation invalidates
the serial and requests interruption. Since DB-API calls cannot be interrupted
safely on every backend, a worker finishes its current call and discards its
result. Closing a tab waits until every owned worker has finished.
"""

from __future__ import annotations

import contextlib
import html
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from fpdb_3_legacy.player_scatter_dialog import PlayerScatterDialog
    from fpdb_3_legacy.research_preflop_dialog import PreflopExportDialog
    from fpdb_3_legacy.research_shared_dialog import SharedHistoryDialog

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import research_browser as rb
from fpdb_3_legacy import research_drilldown as rdrill
from fpdb_3_legacy import research_labels as rlabels
from fpdb_3_legacy import research_presets as presets_lib
from fpdb_3_legacy import research_views as rviews
from fpdb_3_legacy.analytics_query import DIMENSIONS, KNOWN_METRICS, _identity_pairs
from fpdb_3_legacy.cell_colors import install_cell_colors
from fpdb_3_legacy.color_contrast import theme_ink
from fpdb_3_legacy.draw_decision_reference import DrawDecisionReference, reference_from_row
from fpdb_3_legacy.GuiDrillDown import (
    SourceHandsPane,
    install_card_image_delegates,
    live_workers,
    style_signed_measure,
)
from fpdb_3_legacy.GuiResearchViews import CompositionWidget, MoneyWidget, RangeGridWidget
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_research_handoff import (
    UNBOUNDED_METRICS,
    ResearchHandoff,
    bind_preset,
    missing_filters,
)
from fpdb_3_legacy.research_decision_dialog import ResearchExplanationDialog
from fpdb_3_legacy.research_decision_explanations import (
    OPENER_FOLD_TO_THREE_BET,
    OPENER_FOUR_BET,
    VERSIONS,
    DecisionReference,
    ExplanationHandle,
    verify_reference,
)
from fpdb_3_legacy.research_draw_advantage import DRAW_METRICS, DrawAdvantageResearchReport
from fpdb_3_legacy.research_draw_stream import DrawResearchHandle
from fpdb_3_legacy.research_razz_report import RazzResearchReport, razz_rate_key, run_razz_research
from fpdb_3_legacy.research_worker_db import WorkerDatabase, worker_database
from fpdb_3_legacy.responsive_layout import (
    PaneSwitcher,
    ResponsiveSplitter,
    refresh_theme_inks,
    set_theme_ink,
    wrap_in_scroll,
)
from fpdb_3_legacy.ring_stats.styles import get_theme_palette
from fpdb_3_legacy.statistical_repair import stored_rule_statuses
from fpdb_3_legacy.table_export import install_table_export
from fpdb_3_legacy.work_priority import interactive_work

log = get_logger("gui_research_browser")
_DRAW_ADVANTAGE_METRIC = "draw_advantage"
_RAZZ_PUBLIC_METRIC = "razz_public"

# The three values a boolean filter can hold. ``None`` is *Any* -- the value the
# engine skips -- and it is the default, which is the whole point of #329.
#: Where a rendered comparison row keeps the model row it was drawn from, so a
#: sorted table cannot hand the drill a different row than the one clicked.
_COMPARISON_ROW_ROLE: Final = Qt.ItemDataRole.UserRole + 1
_DRAW_RATE_ROLE: Final = Qt.ItemDataRole.UserRole + 2
_DRAW_SOURCE_ROLE: Final = Qt.ItemDataRole.UserRole + 3

_ANY: Any = None
_TRUE: Any = True
_FALSE: Any = False


def _draw_source_hand_id(table: QTableWidget, item: QTableWidgetItem, hand_column: int) -> int | None:
    """Return the persisted hand key attached to the clicked row, if valid."""
    hand_item = table.item(item.row(), hand_column)
    source = hand_item.data(_DRAW_SOURCE_ROLE) if hand_item is not None else None
    hand_id = source.get("database_hand_id") if isinstance(source, dict) else None
    if isinstance(hand_id, bool) or not isinstance(hand_id, int) or hand_id <= 0:
        return None
    return hand_id


def _comparison_measure_text(value: float | None, unit: str, frequency: bool) -> str:  # pylint: disable=too-many-return-statements
    """Format one side of a comparison without hiding its unit."""
    if value is None:
        return ""
    if frequency:
        return f"{value * 100:.1f}%"
    if unit == "cents":
        return f"{value:,.2f} ¢"
    if unit == "bp":
        return f"{value / 100:.1f}%"
    if unit == "centi":
        return f"{value / 100:.2f}"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:g}"


def _comparison_gap_text(value: float | None, unit: str, frequency: bool) -> str:
    if value is None:
        return ""
    if frequency:
        return f"{value * 100:+.1f} pp"
    if unit == "bp":
        return f"{value / 100:+.1f} pp"
    if unit == "cents":
        return f"{value:+,.2f} ¢"
    return _comparison_measure_text(value, unit, frequency)


def _export_draw_snapshot(parent, handle, kind, selection=None):
    if handle._closed:
        QMessageBox.warning(parent, _("Research browser"), _("Unavailable"))
        return
    filename, _filter = QFileDialog.getSaveFileName(parent, _("Export all rows"), "draw-research.jsonl",
                                                    _("JSON lines (*.jsonl)"))
    if not filename:
        return
    temporary = None
    try:
        destination = Path(filename)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                         delete=False) as output:
            temporary = Path(output.name)
            handle.snapshot.export_jsonl(kind, output, selection=selection)
        os.replace(temporary, destination)
    except (OSError, ValueError) as exc:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        QMessageBox.warning(parent, _("Research browser"), str(exc))


class _DrawDecisionLedgerDialog(QDialog):
    """Auditable decision rows behind one Draw Advantage rate cell."""

    def __init__(self, parent: QWidget, rate: Any, rows: Sequence[Mapping[str, Any]],
                 page_loader=None, export_all=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Draw Advantage decision detail"))
        self.resize(1040, 420)
        layout = QVBoxLayout(self)
        round_number = getattr(rate, "draw_number", None)
        rule_version = getattr(rate, "rule_version", "unknown")
        heading = QLabel(
            _("{variant} · {rule} · round {round} · {metric}").format(
                variant=rate.variant,
                rule=rule_version,
                round=round_number if round_number is not None else "—",
                metric=rate.metric.replace("_", " "),
            )
        )
        heading.setWordWrap(True)
        layout.addWidget(heading)
        self._transition_detail = (page_loader is not None and rate.metric not in DRAW_METRICS
                                   or any("transition_kind" in row for row in rows))
        self._page_loader = page_loader
        self._cursor = None
        headers = [
            _("Hand ID"), _("Decision ID"), _("Round"), _("Player ID"),
            _("Opponent ID"), _("Action"), _("Hero drew"), _("Opponent drew"),
            _("State"), _("Numerator"), _("Reason"), _("Street"),
        ]
        if self._transition_detail:
            headers.extend([_("Next action"), _("Next draw"), _("Outcome"), _("Raise exposures")])
        self.table = QTableWidget(len(rows), len(headers), self)
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSortingEnabled(False)
        self.table.itemDoubleClicked.connect(self._open_source_hand)
        self._fill_rows(rows)
        layout.addWidget(self.table)
        self.navigation_status = QLabel(_("Double-click a row to open its source hand in the replayer."))
        layout.addWidget(self.navigation_status)
        if page_loader is not None:
            navigation = QHBoxLayout()
            self.first_page = QPushButton(_("First page"))
            self.next_page = QPushButton(_("Next page"))
            self.first_page.clicked.connect(lambda: self._load_page(None))
            self.next_page.clicked.connect(lambda: self._load_page(self._cursor))
            navigation.addWidget(self.first_page)
            navigation.addWidget(self.next_page)
            if export_all is not None:
                export_button = QPushButton(_("Export all rows"))
                export_button.clicked.connect(export_all)
                navigation.addWidget(export_button)
            navigation.addStretch()
            layout.addLayout(navigation)
            self._load_page(None)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

    def _load_page(self, cursor) -> None:
        page = self._page_loader(cursor)
        if page is None:
            self.next_page.setEnabled(False)
            self.first_page.setEnabled(False)
            self.navigation_status.setText(_("Unavailable"))
            return
        self._cursor = page.next_cursor
        self.first_page.setEnabled(cursor is not None)
        self.next_page.setEnabled(self._cursor is not None)
        self._fill_rows(page.rows)

    def _fill_rows(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self.table.setRowCount(len(rows))
        for row_index, detail in enumerate(rows):
            values = [
                detail.get("hand_id"), detail.get("decision_id"), detail.get("draw_number"),
                detail.get("player_id"), detail.get("opponent_id", detail.get("facing_player")),
                detail.get("action_type"), detail.get("cards_drawn"),
                detail.get("opponent_count", detail.get("opponent_cards_drawn")),
                detail.get("state"), detail.get("numerator"), detail.get("reason"),
                detail.get("street"),
            ]
            if self._transition_detail:
                pressure = ", ".join(
                    f"{exposure['kind']} {exposure['aggressor']} #{exposure['aggression_action_no']}"
                    for exposure in detail.get("pressure_exposures", ())
                )
                values.extend([
                    detail.get("next_action_no"), detail.get("next_count"), detail.get("outcome"), pressure or None,
                ])
            for column, value in enumerate(values):
                text = "—" if value is None else str(value)
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setData(_DRAW_SOURCE_ROLE, dict(detail))
                self.table.setItem(row_index, column, item)
        self.table.resizeColumnsToContents()

    def _open_source_hand(self, item: QTableWidgetItem) -> None:
        source_item = self.table.item(item.row(), 0)
        source = source_item.data(_DRAW_SOURCE_ROLE) if source_item is not None else None
        reference = reference_from_row(source, surface="transition" if "transition_kind" in source else "ledger") \
            if isinstance(source, dict) else None
        if reference is None:
            self.navigation_status.setText(_("Decision ID") + " — " + _("Unavailable"))
            return
        browser = self.parent()
        if hasattr(browser, "_open_in_replayer"):
            available = browser._open_in_replayer([reference.database_hand_id], decision=reference)
            if not available:
                self.navigation_status.setText(_("Decision ID") + " — " + _("Unavailable"))
            else:
                self.navigation_status.setText(_("Double-click a row to open its source hand in the replayer."))


def _result_header_label(column: Any) -> str:  # pylint: disable=too-many-return-statements
    if column.source == "dimension":
        return rlabels.dimension_label(column.key)
    if column.source == "denominator":
        return _("Decisions")
    if column.source == "numerator":
        return _("Actions")
    if column.key == "frequency_bp" or column.unit == "bp":
        return _("Frequency (%)")
    if column.unit == "cents":
        return _(column.heading.title()) + " (¢)"
    if column.unit == "count":
        return _("Count")
    if column.unit == "bb/100":
        return _(column.heading.title()) + " (BB/100)"
    return _(column.heading.title())


#: Kept under its old name so the panes that already import it from here keep
#: working; the connection itself now lives in a Qt-free module, because the
#: drill-down pane needs the same borrowed connection and must not import a
#: window to get one (#366).
_WorkerDatabase = WorkerDatabase
_worker_database = worker_database


def _close_draw_result(result: Any) -> None:
    """Release a discarded worker result, including the scoped result tuple."""
    if isinstance(result, (DrawResearchHandle, ExplanationHandle)):
        result.close()
    elif isinstance(result, tuple) and result:
        _close_draw_result(result[0])


class _QueryWorker(QThread):
    """One analytics task on its own thread; the UI stays responsive.

    The task is a callable taking a database, so one worker serves a single
    preset query and the several queries a grid, a composition or a money
    report needs. From the widget's point of view they are the same thing:
    work that must not run on the Qt event loop.
    """

    finished_ok = Signal(object, int)  # result, emitting query serial
    failed = Signal(str, int)

    def __init__(self, db: Any, task: Any, serial: int, parent=None) -> None:
        super().__init__(parent)
        self._db = db
        self._task = task
        self._serial = serial

    @property
    def serial(self) -> int:
        return self._serial

    def run(self) -> None:
        with interactive_work("research-query"):
            self._run_query()

    def _run_query(self) -> None:
        try:
            with _worker_database(self._db) as db:
                result = self._task(db)
        except Exception as exc:  # noqa: BLE001 - worker boundary reports errors via signal.
            if self.isInterruptionRequested():
                return
            log.exception("Research query failed")
            self.failed.emit(str(exc), self.serial)
            return
        # DB-API calls cannot be interrupted safely on every supported backend.
        # A cancelled task therefore finishes its current call, then drops the
        # result before it can queue a UI callback.
        if self.isInterruptionRequested():
            log.debug("Research query cancelled after worker returned: serial=%d", self.serial)
            _close_draw_result(result)
            return
        self.finished_ok.emit(result, self.serial)


class _DrillWorker(QThread):
    """One drill-down: the hands behind a result row."""

    finished_ok = Signal(object, int)
    failed = Signal(str, int)

    def __init__(self, db: Any, row_query: Any, group: dict[str, Any], numerator: bool, serial: int, parent=None) -> None:
        super().__init__(parent)
        self._db = db
        self._query = row_query
        self._group = group
        self._numerator = numerator
        self._serial = serial

    @property
    def serial(self) -> int:
        return self._serial

    def run(self) -> None:
        with interactive_work("research-drilldown"):
            self._run_drilldown()

    def _run_drilldown(self) -> None:
        try:
            with _worker_database(self._db) as db:
                drill = rb.run_drill_down(db, self._query, group=self._group, numerator_only=self._numerator)
        except Exception as exc:  # noqa: BLE001
            if self.isInterruptionRequested():
                return
            log.exception("Research drill-down failed")
            self.failed.emit(str(exc), self.serial)
            return
        if self.isInterruptionRequested():
            log.debug("Research drill-down cancelled after worker returned: serial=%d", self.serial)
            return
        self.finished_ok.emit(drill, self.serial)


#: The filters the form opens with. Hero says who the question is about;
#: game and limit stop the first answer silently averaging two games (#355).
_DEFAULT_FILTERS: Final[tuple[str, ...]] = ("hero", "game", "limit", "primary_situation")

#: The widths the three panes need to be *read* side by side, measured from
#: their own content with the production theme: the filter rows want 624 px, the
#: results table 402 and the hands list 260. The splitter used to hand each pane
#: a third of whatever it had, so at 1600 px the filter pane still had 33 px of
#: its rows out of sight -- "Add breakdown" and "Save / Delete" sat permanently
#: half outside it, on a screen wide enough to show them.
PANE_WIDTHS: Final[tuple[int, int, int]] = (624, 480, 260)

#: Below this the panes are stacked and shown one at a time. Measured on the
#: splitter itself, which is what carries the threshold, so it is the three
#: widths above plus the two handles between them -- 1302 px. A window that can
#: hold three readable panes gets three; a narrower one gets one at a time.
STACK_BELOW_WIDTH = sum(PANE_WIDTHS) + 2 * 8


class _ChoiceCombo(QComboBox):
    """A compact multi-select: one item per choice, toggled in place (#329).

    A ``QComboBox`` rather than a list because the filter pane is narrow and
    most domains have fewer than a dozen values. The chosen tokens are sent to
    the engine unchanged; only the item *text* carries the tick, so the control
    can never invent a value the engine does not know.
    """

    toggled = Signal()

    def __init__(self, choices, parent=None) -> None:
        super().__init__(parent)
        self._choices = tuple(choices)
        self._selected: list[str] = []
        for choice in self._choices:
            self.addItem(choice.label, choice.value)
        self.setToolTip(_("Add or remove one of the known values."))
        # ``activated[int]`` names the index overload explicitly: the plain
        # ``activated`` also has a text overload PySide may pick instead.
        self.activated[int].connect(self._toggle)
        # Nothing is chosen yet, and the control has to say so. Left as Qt
        # builds it, a combo shows its first item: a filter just added read as
        # "Situation = open raise" while the query carried no situation at all,
        # so a question that had been narrowed on screen ran against every
        # decision in the database and answered something else entirely (#353).
        self.setPlaceholderText(_("Choose one or more…"))
        self.sync()

    def _toggle(self, index: int) -> None:
        if index < 0:
            return
        value = self.itemData(index)
        if value in self._selected:
            self._selected.remove(value)
        else:
            self._selected.append(value)
        self.sync()
        self.toggled.emit()

    def sync(self) -> None:
        """Re-render the item texts from the selection (no signal is emitted)."""
        for index, choice in enumerate(self._choices):
            mark = "✔" if choice.value in self._selected else "＋"
            self.setItemText(index, f"{mark} {choice.label}")
        self.setCurrentIndex(-1)

    def values(self) -> list[str]:
        return list(self._selected)

    def set_values(self, values) -> None:
        self._selected = [str(value) for value in values]
        self.sync()


class _FilterRow(QWidget):  # pylint: disable=too-many-instance-attributes
    """One filter's input row: the labelled picker, the value widget, the remove.

    Which value widget is built depends on the filter's ``value_kind`` *and* on
    the mode:

    * ``bool``  -> a tri-state combo (Any / Yes / No) in both modes;
    * ``range`` -> two number fields, unit-labelled;
    * ``set``/``flags`` with a closed domain -> a choice selector with poker
      labels and the raw comma-separated field with technical names;
    * anything else -> the raw field, because the domain really is open.
    """

    changed = Signal()
    removed = Signal(object)

    def __init__(self, spec: rb.FilterSpec, expert: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._ink_sites: list[tuple[QLabel, str, str, bool]] = []
        self.spec = spec
        self._expert = expert
        self._loaded_identity: tuple[str, Any] | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 2)

        # The engine name only shows with technical names: #329 is explicit that the
        # internal vocabulary belongs there and not in the default surface.
        self.name_label = QLabel(spec.name if expert else spec.label)
        tooltip = f"{spec.label}: {spec.user_description}" if spec.user_description else spec.label
        if spec.description:
            tooltip += f"\n\n{'Engine filter' if expert else 'Engine name'}: {spec.name} ({spec.description})"
        self.name_label.setToolTip(tooltip)
        self.name_label.setMinimumWidth(150)
        layout.addWidget(self.name_label)

        self.value_edit: QWidget
        self.any_combo: QComboBox | None = None
        self.choice_combo: _ChoiceCombo | None = None
        if spec.value_kind == "bool":
            self._build_bool_widget(layout)
        elif spec.value_kind == "range":
            self._build_range_widget(layout)
        else:
            self._build_text_widget(layout)
        layout.addStretch()

        self.remove_button = QLabel("✕")
        self.remove_button.setToolTip(_("Remove this filter"))
        set_theme_ink(self._ink_sites, self.remove_button, "muted_text", "font-weight: bold;")
        self.remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_button.mousePressEvent = lambda _event: self.removed.emit(self)  # type: ignore[assignment,misc]
        layout.addWidget(self.remove_button)

    def refresh_theme(self, colors=None, _theme_colors=None) -> None:
        """Re-derive this row's ink on a theme switch; apply_legacy_polish calls this (Review P2, #1316)."""
        refresh_theme_inks(self._ink_sites, colors)

    # -- widget construction -------------------------------------------------

    def _build_bool_widget(self, layout: QHBoxLayout) -> None:
        """Any / Yes / No: an untouched control states no condition at all."""
        combo = QComboBox()
        for label, value in ((_("Any"), _ANY), (_("Yes"), _TRUE), (_("No"), _FALSE)):
            combo.addItem(label, value)
        combo.setCurrentIndex(0)
        combo.currentIndexChanged.connect(lambda _: self.changed.emit())
        combo.setToolTip(_("Any leaves the condition out of the query entirely."))
        self.any_combo = combo
        self.value_edit = combo
        layout.addWidget(combo)

    def _build_range_widget(self, layout: QHBoxLayout) -> None:
        unit = self.spec.unit
        low = QDoubleSpinBox()
        low.setRange(rb.RANGE_CONTROL_MIN, rb.RANGE_CONTROL_MAX)
        low.setDecimals(rb.RANGE_CONTROL_DECIMALS)
        low.setSpecialValueText(" ")
        high = QDoubleSpinBox()
        high.setRange(rb.RANGE_CONTROL_MIN, rb.RANGE_CONTROL_MAX)
        high.setDecimals(rb.RANGE_CONTROL_DECIMALS)
        high.setSpecialValueText(" ")
        for spin in (low, high):
            if unit:
                spin.setSuffix(f" {unit}")
            # ``value()`` reads a spin sitting at its minimum as "no bound",
            # and ``setSpecialValueText`` is what shows that state blank. Qt
            # starts a spin at 0, not at its minimum, so an untouched range row
            # read back as [0, 0] -- a filter on the stack nobody asked for.
            spin.setValue(spin.minimum())
            spin.valueChanged.connect(lambda _: self.changed.emit())
        self.low_spin = low
        self.high_spin = high
        layout.addWidget(QLabel(_("from")))
        layout.addWidget(low)
        layout.addWidget(QLabel(_("to")))
        layout.addWidget(high)

    def _build_text_widget(self, layout: QHBoxLayout) -> None:
        edit = QLineEdit()
        self.value_edit = edit
        if not self._expert and self.spec.choices:
            # A closed domain: the selector is the control, and the field is a
            # read-only echo of the tokens it holds. A list read from the
            # database is not closed -- it is as fresh as the last read, and an
            # import can add a game while this pane is open -- so that one stays
            # typable, or the picker would be a cage rather than a shortcut
            # (#355).
            edit.setReadOnly(not self.spec.from_database)
            if self.spec.from_database:
                edit.setPlaceholderText(_("or type a value"))
            combo = _ChoiceCombo(self.spec.choices)
            combo.toggled.connect(self._on_choice_toggled)
            self.choice_combo = combo
            layout.addWidget(combo)
        elif not self._expert and self.spec.examples:
            edit.setPlaceholderText(_("e.g. {example}").format(example=self.spec.examples[0]))
        edit.editingFinished.connect(self.changed.emit)
        layout.addWidget(edit)

    def _on_choice_toggled(self) -> None:
        if self.choice_combo is not None and isinstance(self.value_edit, QLineEdit):
            self.value_edit.setText(", ".join(self.choice_combo.values()))
        self.changed.emit()

    # -- value ---------------------------------------------------------------

    def value(self) -> Any:
        """The filter value as the engine vocabulary, or None to skip.

        ``None`` means *no filter*: the engine's ``compile_filters`` skips it,
        and that is exactly what an untouched control must produce. A text
        field is read by ``research_browser.text_value``, the same rule a
        preset's own values are checked against (#411).
        """
        kind = self.spec.value_kind
        if kind == "bool":
            combo = self.any_combo
            if combo is None:
                raise TypeError("a boolean filter must use the tri-state selector")
            return combo.currentData()
        if kind == "range":
            low = self.low_spin.value()
            high = self.high_spin.value()
            out_low = None if low == self.low_spin.minimum() else low
            out_high = None if high == self.high_spin.minimum() else high
            if out_low is None and out_high is None:
                return None
            return [out_low, out_high]
        edit = self.value_edit
        if not isinstance(edit, QLineEdit):
            raise TypeError("a text filter must use a line edit")
        if self._loaded_identity is not None and edit.text() == self._loaded_identity[0]:
            return self._loaded_identity[1]
        return rb.text_value(edit.text())

    def set_value(self, value: Any) -> None:
        """Write one engine value back into the control (preset load, mode switch)."""
        kind = self.spec.value_kind
        if kind == "bool":
            combo = self.any_combo
            if combo is None:
                raise TypeError("a boolean filter must use the tri-state selector")
            index = 0
            if value is True:
                index = combo.findData(True)
            elif value is False:
                index = combo.findData(False)
            combo.setCurrentIndex(max(index, 0))
            return
        if kind == "range":
            bounds = list(value) if isinstance(value, (list, tuple)) else []
            for spin, bound in zip((self.low_spin, self.high_spin), bounds):
                # A missing bound is the control's blank sentinel, never
                # whatever the spin happens to hold: a preset's [null, 40] has
                # to load as "up to 40" and not as "0 to 40" (#411).
                spin.setValue(spin.minimum() if bound is None else float(bound))
            return
        edit = self.value_edit
        if not isinstance(edit, QLineEdit):
            raise TypeError("a text filter must use a line edit")
        if self.spec.name == "identity" and value is not None:
            text = ", ".join(f"{site}:{alias}" for site, alias in _identity_pairs(value))
            edit.setText(text)
            self._loaded_identity = (text, value)
            return
        self._loaded_identity = None
        tokens = [str(part) for part in value] if isinstance(value, (list, tuple)) else [str(value)]
        edit.setText(", ".join(tokens))
        if self.choice_combo is not None:
            self.choice_combo.set_values(tokens)


class _BreakdownPicker(QWidget):
    """The structured "Break down by" control (#329).

    The engine vocabulary stays the value: the picker holds dimension *names*
    and renders their labels, so switching the list around can never produce a
    dimension the query engine does not know. Adding is a combo of the
    dimensions that make sense to break a result down by; removing is the ✕ on
    the dimension's own chip.
    """

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._ink_sites: list[tuple[QLabel, str, str, bool]] = []
        self._dimensions: list[str] = []
        self._expert = False
        self._rows = QVBoxLayout()
        self._rows.setContentsMargins(0, 2, 0, 0)
        self._rows.setSpacing(2)

        self.add_combo = QComboBox()
        self.add_combo.setToolTip(_("Choose a dimension to split the result by."))
        self.add_button = QLabel(_("＋ Add breakdown"))
        set_theme_ink(self._ink_sites, self.add_button, "text", "font-weight: bold;")
        self.add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_button.setToolTip(_("Add the selected dimension to the breakdown."))
        self.add_button.mousePressEvent = lambda _event: self._add_current()  # type: ignore[assignment]

        add_row = QHBoxLayout()
        add_row.setContentsMargins(0, 0, 0, 0)
        add_row.addWidget(self.add_combo, 1)
        add_row.addWidget(self.add_button)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)
        self._rows_container = QWidget()
        self._rows_container.setLayout(self._rows)
        outer.addWidget(self._rows_container)
        outer.addLayout(add_row)
        self.refresh_choices()

    # -- the dimension list ---------------------------------------------------

    def dimensions(self) -> tuple[str, ...]:
        return tuple(self._dimensions)

    def set_dimensions(self, names) -> None:
        """Replace the list without notifying: the caller owns the change."""
        known = [str(name) for name in names if str(name) in DIMENSIONS]
        if known == self._dimensions:
            return
        self._dimensions = known
        self._render()

    def set_expert(self, expert: bool) -> None:
        """Technical names offer every dimension; poker labels the common ones."""
        self._expert = expert
        self.refresh_choices()

    def refresh_choices(self) -> None:
        specs = [
            spec
            for spec in rb.DIMENSION_SPECS
            if self._expert or spec.beginner or spec.name in self._dimensions
        ]
        self.add_combo.clear()
        for spec in specs:
            if spec.name in self._dimensions:
                continue
            self.add_combo.addItem(spec.label, spec.name)
        self.add_combo.setEnabled(self.add_combo.count() > 0)

    def _add_current(self) -> None:
        name = self.add_combo.currentData()
        if not name or name in self._dimensions:
            return
        self._dimensions.append(name)
        self._render()
        self.changed.emit()

    def _remove(self, name: str) -> None:
        if name in self._dimensions:
            self._dimensions.remove(name)
            self._render()
            self.changed.emit()

    def _render(self, palette=None) -> None:
        while self._rows.count():
            item = self._rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        if palette is None:
            palette = get_theme_palette()
        chip_ink = theme_ink(palette, "text")
        close_ink = theme_ink(palette, "muted_text")
        for name in self._dimensions:
            chip = QWidget()
            chip_layout = QHBoxLayout(chip)
            chip_layout.setContentsMargins(0, 0, 0, 0)
            chip_layout.setSpacing(4)
            label = QLabel(f"[ {rlabels.dimension_label(name)} ]")
            label.setStyleSheet(f"color: {chip_ink};")
            close = QLabel("✕")
            close.setStyleSheet(f"color: {close_ink}; font-weight: bold;")
            close.setCursor(Qt.CursorShape.PointingHandCursor)
            close.setToolTip(_("Remove this breakdown"))
            close.mousePressEvent = lambda _event, name=name: self._remove(name)  # type: ignore[assignment,misc]
            chip_layout.addWidget(label)
            chip_layout.addWidget(close)
            chip_layout.addStretch()
            self._rows.addWidget(chip)
        self._rows_container.setVisible(bool(self._dimensions))
        self.refresh_choices()

    def refresh_theme(self, colors=None, _theme_colors=None) -> None:
        """Re-derive this picker's inks on a theme switch; apply_legacy_polish calls this (Review P2, #1316).

        The chips are rebuilt from the current dimensions rather than registered,
        so their inks come from the same palette pass as any other re-render.
        """
        refresh_theme_inks(self._ink_sites, colors)
        self._render(colors)


class GuiResearchBrowser(QWidget):  # pylint: disable=too-many-instance-attributes
    """The three-pane research browser tab (issues #303 and #329)."""

    #: "Back to the replay" (#987): the origin of the handoff this window holds.
    replay_return_requested = Signal(object)

    def __init__(self, config, querylist, mainwin, db=None, parent=None) -> None:
        super().__init__(parent)
        self.conf = config
        self.main_window = mainwin
        self.sql = querylist
        self._spec_cache: dict[str, rb.FilterSpec] = {}
        #: A loaded preset's numerator, which no control can hold (#357).
        self._numerator: dict[str, Any] = {}
        self._preset_cutoff: dict[str, Any] | None = None
        self._scope: Any = None
        self.db = db
        if self.db is None:
            from fpdb_3_legacy.Database import Database

            self.db = Database(config, sql=querylist)
        self._owns_db = db is None

        self.presets = rb.ResearchPresets()
        self._query_serial = 0
        self._drill_serial = 0
        self._worker: _QueryWorker | None = None
        self._drill_worker: _DrillWorker | None = None
        # Cancelled QThreads still finish their database work. Keep a strong
        # reference until they do, otherwise Qt can destroy a running child
        # during fixture/tab teardown and abort the process (#393).
        self._retired_workers: list[QThread] = []
        self._last_result: Any = None
        self._draw_handle: DrawResearchHandle | None = None
        self._explanation_handle: ExplanationHandle | None = None
        self._explanation_dialog: ResearchExplanationDialog | None = None
        self._scatter_dialog: PlayerScatterDialog | None = None
        self._shared_history_dialog: SharedHistoryDialog | None = None
        self._preflop_export_dialog: PreflopExportDialog | None = None
        self._explained_running_serial: int | None = None
        self._draw_pair_cursor: Any = None
        self._filter_rows: list[_FilterRow] = []
        self._current_query: Any = None
        self._current_group: dict[str, Any] = {}
        self._expert = False
        self._has_run = False
        self._syncing_breakdown = False
        self._builtins: Any = None
        # The view the workbench is answering (#331). ``None`` is the landing
        # state: the controls are the two default filters and a plain table is
        # what a query returns, which is exactly what the tab did before views
        # existed.
        self._active_view: rviews.ViewSpec | None = None
        # Widget-local inks derived from the theme, registered as they are written
        # so refresh_theme can re-derive them when the theme changes (Review P2, #1316).
        self._ink_sites: list[tuple[QLabel, str, str, bool]] = []
        # A Replayer decision this window asks about, before its hand (#987).
        # Set once, by ``bind_to_replay``, and never cleared: every question the
        # window then asks is bound to it.
        self._historical: ResearchHandoff | None = None

        self._build_ui()
        self._refresh_presets()
        self._add_default_filters()
        self._refresh_empty_state()
        self._update_summary()

    # -- UI construction ----------------------------------------------------

    def _build_ui(self) -> None:
        c = get_theme_palette()
        muted = c.get("muted_text", "#a0aec0")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        # Three panes side by side need the width they were designed for, and
        # the filter pane is the first to suffer: squeezed, its rows are all
        # scrollbar and the Run button sits below the fold. Each pane is
        # therefore given the width its own content measured at, and the panes
        # only stack once the window is narrower than the three of them
        # together -- below that, one at a time at full width is more readable
        # than three columns of scrollbar. The results get the largest share of
        # the height because they are what the reader came for.
        self.splitter = ResponsiveSplitter(Qt.Orientation.Horizontal, self)
        # Allow the first layout pass to reach the narrow breakpoint. Otherwise
        # the horizontal children's minimum widths prevent the splitter from
        # shrinking far enough to switch to its stacked arrangement.
        self.splitter.setMinimumWidth(1)
        self.splitter.set_narrow_below(STACK_BELOW_WIDTH)
        self.splitter.set_narrow_sizes([210, 300, 190])
        # Each pane scrolls. Stacked, three panes add their minimum heights up,
        # and the tall children -- the 13 x 13 range grid, the tables -- made the
        # stack taller than the window it was meant to fit. A scroll area reports
        # the small minimum of a viewport instead of the tall minimum of its
        # content, so the stack fits any height and each pane scrolls internally.
        # The filter list is pinned to the top of its pane; the results and the
        # hands fill theirs, because a table that does not fill its pane is a
        # table with a strip of dead space above it. Only the filter pane scrolls
        # sideways, and only as a safety net: given its measured width a filter
        # row fits, and the scrollbar is there for a window dragged below it.
        self.filters_pane = wrap_in_scroll(self._build_filters_pane(muted), horizontal=True)
        self.filters_pane.setMinimumWidth(280)
        # A narrow results pane clips the elapsed label and explanatory text.
        # Keep room for the header, with horizontal scrolling for larger fonts.
        self.results_pane = wrap_in_scroll(self._build_results_pane(muted), top_aligned=False, horizontal=True)
        self.results_pane.setMinimumWidth(480)
        self.hands_pane = wrap_in_scroll(self._build_hands_pane(muted), top_aligned=False)
        self.hands_pane.setMinimumWidth(280)
        self.splitter.addWidget(self.filters_pane)
        self.splitter.addWidget(self.results_pane)
        self.splitter.addWidget(self.hands_pane)
        # The measured widths, not equal thirds: each pane opens at the width its
        # content asked for. Extra room on a larger screen is shared between them.
        self.splitter.setSizes(list(PANE_WIDTHS))

        # Stacked, the three panes share the height and each gets a third of it:
        # the results table shows a handful of rows and the reader scrolls three
        # times as much to see the same thing. The bar shows one pane at a time
        # so the chosen pane takes the whole height; it is hidden again as soon
        # as the panes fit side by side, where the splitter is the better tool.
        self.pane_switcher = PaneSwitcher(
            self,
            self.splitter,
            self._panes(),
            (_("Filters"), _("Results"), _("Hands")),
            sizes=PANE_WIDTHS,
        )
        self.narrow_view_bar = self.pane_switcher.bar
        # Above the panes, so the bound is in view whichever pane is shown (#987).
        self._build_historical_banner(layout)
        layout.addWidget(self.narrow_view_bar)
        layout.addWidget(self.splitter)
        self.splitter.stacked_changed.connect(self._on_stacked_changed)
        self._on_stacked_changed(self.splitter.is_stacked())

    def _panes(self) -> list[QWidget]:
        return [self.filters_pane, self.results_pane, self.hands_pane]

    def showEvent(self, event) -> None:  # noqa: ANN001 - Qt signature  # pylint: disable=invalid-name
        super().showEvent(event)
        # A window that opens narrow is stacked from the first layout pass and
        # so never emits a change; syncing here is what puts the bar on screen.
        self._on_stacked_changed(self.splitter.is_stacked())

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt signature  # pylint: disable=invalid-name
        super().resizeEvent(event)
        # The splitter decides on its own width, which the layout updates before
        # this handler runs. Re-syncing covers the arrangement that was already
        # in force, and is a no-op when nothing changed.
        self._on_stacked_changed(self.splitter.is_stacked())

    def _on_stacked_changed(self, stacked: bool) -> None:
        """One pane at a time once the panes are stacked, all three when not."""
        self.pane_switcher.set_switching(stacked)

    def refresh_theme(self, colors=None, _theme_colors=None) -> None:
        """Re-derive this browser's widget-local inks on a theme switch (Review P2, #1316).

        ThemeManager.apply_legacy_polish calls this on every live widget after
        fpdb.pyw::change_theme applies the new theme; the browser is never rebuilt,
        so the inks written into its widget-local stylesheets at build time are
        re-derived here from the fresh palette. The filter rows and the breakdown
        picker are widgets of their own and get their own hook call.
        """
        refresh_theme_inks(self._ink_sites, colors)

    def _build_view_row(self, filters_layout: QVBoxLayout, muted: str) -> None:  # pylint: disable=unused-argument
        """Which question the workbench is answering (#331).

        Above everything else on purpose: the view is the question, and the
        filters below it are how that question is narrowed. ``None`` is the
        landing state -- nothing chosen yet -- so the first thing a reader sees
        is still the explanation of what this tab is.
        """
        row = QHBoxLayout()
        label = QLabel(_("View"))
        set_theme_ink(self._ink_sites, label, "muted_text", "font-weight: bold; font-size: 11px; text-transform: uppercase;")
        row.addWidget(label)
        self.view_combo = QComboBox()
        self.view_combo.addItem(_("Ask your own question"), None)
        for spec in rviews.VIEWS:
            self.view_combo.addItem(_(spec.label), spec.id)
            self.view_combo.setItemData(
                self.view_combo.count() - 1, _(spec.question), Qt.ItemDataRole.ToolTipRole,
            )
        self.view_combo.setToolTip(_("Pick one of the answers this workbench knows how to show."))
        row.addWidget(self.view_combo, 1)
        filters_layout.addLayout(row)
        self.view_question = QLabel("")
        self.view_question.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.view_question, "muted_text", "font-size: 11px;")
        filters_layout.addWidget(self.view_question)
        self.scatter_button = QPushButton(_("Player scatter plot…"))
        self.scatter_button.clicked.connect(self.open_player_scatter)
        filters_layout.addWidget(self.scatter_button)
        self.preflop_export_button = QPushButton(_("Export preflop opportunities…"))
        self.preflop_export_button.clicked.connect(self._open_preflop_export)
        filters_layout.addWidget(self.preflop_export_button)
        self.view_combo.currentIndexChanged.connect(self.on_view_changed)

    def _open_preflop_export(self) -> None:
        """Review a local export of the current filter population."""
        from .research_preflop_dialog import PreflopExportDialog

        if self._preflop_export_dialog is not None:
            self._preflop_export_dialog.raise_()
            self._preflop_export_dialog.activateWindow()
            return
        preset = self.current_preset()
        if "cutoff" in preset:
            QMessageBox.information(self, _("Preflop export"), _("Remove the historical cutoff before exporting."))
            return
        try:
            dialog = PreflopExportDialog(self, self.db, preset["filters"], _QueryWorker, self._retire_worker)
        except ValueError as exc:
            QMessageBox.information(self, _("Preflop export"), str(exc))
            return
        self._preflop_export_dialog = dialog
        dialog.destroyed.connect(lambda: setattr(self, "_preflop_export_dialog", None))
        dialog.show()

    def open_player_scatter(self) -> None:
        """Open a post-session view without replacing the current Research query."""
        from fpdb_3_legacy.player_scatter_dialog import PlayerScatterDialog

        if self._scatter_dialog is None:
            dialog = PlayerScatterDialog(self.db, self._open_in_replayer, self)
            self._scatter_dialog = dialog
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.finished.connect(lambda _result: setattr(self, "_scatter_dialog", None))
        self._scatter_dialog.show()
        self._scatter_dialog.raise_()
        self._scatter_dialog.activateWindow()

    def _build_filters_pane(self, muted: str) -> QWidget:
        """Pane 1: the mode, the filter list, the metric, the breakdown, presets."""
        filters_pane = QWidget()
        filters_layout = QVBoxLayout(filters_pane)
        filters_layout.setContentsMargins(0, 0, 4, 0)

        self._build_view_row(filters_layout, muted)
        self._build_vocabulary_row(filters_layout)
        title = QLabel(_("Filters"))
        set_theme_ink(self._ink_sites, title, "muted_text", "font-weight: bold; font-size: 11px; text-transform: uppercase;")
        filters_layout.addWidget(title)
        self._build_filter_picker_row(filters_layout)

        self.filter_rows_widget = QWidget()
        self.filter_rows_layout = QVBoxLayout(self.filter_rows_widget)
        self.filter_rows_layout.setContentsMargins(0, 4, 0, 0)
        # No stretch on the rows container: giving it the leftover height made
        # every filter row a tall band with its controls floating in the middle,
        # which is what pushed Run and the presets off the bottom of the pane.
        # The stretch below absorbs the leftover room instead, so the rows keep
        # their natural height and the pane reads top to bottom.
        filters_layout.addWidget(self.filter_rows_widget)

        self._build_breakdown_controls(filters_layout)

        buttons_layout = QHBoxLayout()
        self._build_run_buttons(buttons_layout, muted)
        filters_layout.addLayout(buttons_layout)
        self.shared_history_button = QPushButton(_("Shared history · Reverse HUD"))
        self.shared_history_button.clicked.connect(self._open_shared_history)
        filters_layout.addWidget(self.shared_history_button)

        self.summary_label = QLabel("")
        # Player names come from hand histories: never let one be read as markup.
        self.summary_label.setTextFormat(Qt.TextFormat.PlainText)
        self.summary_label.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.summary_label, "muted_text", "font-size: 11px; font-style: italic;")
        self.summary_label.setToolTip(_("The question the controls above currently ask."))
        filters_layout.addWidget(self.summary_label)

        preset_layout = QHBoxLayout()
        self.preset_combo = QComboBox()
        # Searchable (#330): typing filters the shipped library instead of
        # scrolling forty entries. ``NoInsert`` keeps whatever is typed from
        # becoming a new item.
        self.preset_combo.setEditable(True)
        self.preset_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        # Connected once: ``_refresh_presets`` rewrites the items and must not
        # add a second connection each time (which would run a preset twice).
        self.preset_combo.currentIndexChanged.connect(self._apply_preset)
        preset_layout.addWidget(self.preset_combo, 1)
        self._build_preset_buttons(preset_layout, muted)
        filters_layout.addLayout(preset_layout)

        self.preset_note = QLabel("")
        self.preset_note.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.preset_note, "muted_text", "font-size: 11px;")
        filters_layout.addWidget(self.preset_note)
        filters_layout.addStretch(1)
        return filters_pane

    def _build_historical_banner(self, parent_layout: QVBoxLayout) -> None:
        """The bound a Replayer handoff puts on every question, and the way back (#987)."""
        self.historical_banner = QWidget()
        self.historical_banner.setObjectName("researchHistoricalBound")
        # One line of text: side by side, the panes' layout must not hand it the spare height.
        self.historical_banner.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        banner_layout = QHBoxLayout(self.historical_banner)
        banner_layout.setContentsMargins(0, 0, 0, 6)
        self.historical_label = QLabel("")
        self.historical_label.setTextFormat(Qt.TextFormat.PlainText)
        self.historical_label.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.historical_label, "text", "font-weight: bold; font-size: 11px;")
        banner_layout.addWidget(self.historical_label, 1)
        self.replay_return_button = QPushButton(_("Back to the replay"))
        self.replay_return_button.setToolTip(_("Show the replayed hand again, at the frame before this decision"))
        self.replay_return_button.clicked.connect(self._return_to_replay)
        banner_layout.addWidget(self.replay_return_button)
        self.historical_banner.setVisible(False)
        parent_layout.addWidget(self.historical_banner)

    @property
    def historical_handoff(self) -> ResearchHandoff | None:
        """The Replayer decision every question here is bound to, or ``None``."""
        return self._historical

    def bind_to_replay(self, handoff: ResearchHandoff, *, run: bool = True) -> None:
        """Ask about one replayed decision, with only the hands played before it.

        The population and the cutoff are locked for the life of the window: a
        preset, a view or an edited filter narrows the question, never widens it
        (:func:`replay_research_handoff.bind_preset`). The spot -- the street and
        the seat -- fills ordinary filter rows the reader may change.
        """
        if self._historical is not None and self._historical != handoff:
            raise ValueError("This Research window is already bound to another replayed decision")
        self._historical = handoff
        preset = handoff.preset()
        self._fill_builder({**preset, "filters": dict(handoff.spot)})
        cutoff = handoff.cutoff_text
        self.historical_label.setText(
            _("Before {cutoff} UTC: the hands of {player} on {site} that started before replayed hand {hand}.").format(
                cutoff=cutoff, player=handoff.player, site=handoff.site, hand=handoff.origin.site_hand_no,
            )
        )
        locked = _("Locked: {filters}").format(
            filters=", ".join(f"{name}={value}" for name, value in sorted(handoff.locked_filters().items()))
        )
        # A tooltip has no plain-text mode: escape the player names it carries.
        self.historical_label.setToolTip(f"<qt>{html.escape(locked)}</qt>")
        self.historical_banner.setVisible(True)
        # Both read populations of their own, which the cutoff cannot reach.
        for button in (self.scatter_button, self.shared_history_button):
            button.setEnabled(False)
            button.setToolTip(_("Not available here: it cannot be limited to the hands before the replayed one"))
        self._update_summary()
        if run:
            self.run_query()

    def _return_to_replay(self) -> None:
        if self._historical is not None:
            self.replay_return_requested.emit(self._historical.origin)

    def _historical_refusal(self, preset: Mapping[str, Any]) -> str:
        """Why the bound window cannot ask ``preset``, or ``""`` when it can."""
        handoff = self._historical
        if handoff is None:
            return ""
        if preset["metric"] in UNBOUNDED_METRICS or preset["metric"] in VERSIONS:
            return _("This measure cannot be limited to the hands before the replayed one.")
        if self.compare_check.isChecked():
            return _("A comparison with the field cannot keep the replayed player's population.")
        missing = missing_filters(preset, handoff)
        if missing:
            return _("This question would lose the replayed population ({names}).").format(names=", ".join(missing))
        return ""

    def _open_shared_history(self):
        from .research_shared_dialog import SharedHistoryDialog

        if self._shared_history_dialog is not None:
            self._shared_history_dialog.raise_()
            self._shared_history_dialog.activateWindow()
            return
        try:
            dialog = SharedHistoryDialog(
                self, self.db, self.current_preset()["filters"], _QueryWorker, self._retire_worker,
                lambda hand, actor, action, kind: self._open_in_replayer([hand], shared_decision=(actor, action, kind)),
            )
        except ValueError as exc:
            QMessageBox.information(self, _("Shared history"), str(exc))
            return
        self._shared_history_dialog = dialog
        dialog.destroyed.connect(lambda: setattr(self, "_shared_history_dialog", None))
        dialog.show()

    def _build_vocabulary_row(self, filters_layout: QVBoxLayout) -> None:
        """Choose readable poker labels or the engine's technical names."""
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel(_("Vocabulary")))
        self.vocabulary_combo = QComboBox()
        self.vocabulary_combo.addItem(_("Poker labels"), False)
        self.vocabulary_combo.addItem(_("Technical names"), True)
        self.vocabulary_combo.setToolTip(
            _("Poker labels use the terminology most readers see at the table.\n"
              "Technical names expose the analytics engine's fields and values."),
        )
        self.vocabulary_combo.currentIndexChanged.connect(self._on_vocabulary_changed)
        mode_row.addWidget(self.vocabulary_combo, 1)
        filters_layout.addLayout(mode_row)

    def _build_filter_picker_row(self, filters_layout: QVBoxLayout) -> None:
        """The group and filter pickers that add a filter row."""
        add_layout = QHBoxLayout()
        self.filter_group_combo = QComboBox()
        self.filter_group_combo.currentIndexChanged.connect(self._fill_filter_picker)
        self.filter_picker = QComboBox()
        add_layout.addWidget(self.filter_group_combo)
        add_layout.addWidget(self.filter_picker, 1)
        self.add_filter_button = QLabel("+")
        self.add_filter_button.setToolTip(_("Add this filter"))
        set_theme_ink(self._ink_sites, self.add_filter_button, "text", "font-weight: bold; font-size: 16px;")
        self.add_filter_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_filter_button.mousePressEvent = lambda _event: self._add_picked_filter()  # type: ignore[assignment]
        add_layout.addWidget(self.add_filter_button)
        filters_layout.addLayout(add_layout)
        self._fill_group_picker()
        self._fill_filter_picker()

    def _build_breakdown_controls(self, filters_layout: QVBoxLayout) -> None:
        """The metric, the structured breakdown and the expert text field."""
        self.metric_combo = QComboBox()
        self._fill_metric_combo()
        self.set_metric("fold_frequency")
        self.metric_combo.currentIndexChanged.connect(lambda _index: self._metric_changed())
        self.metric_combo.currentTextChanged.connect(lambda _: self._update_summary())
        self.metric_combo.currentTextChanged.connect(lambda _: self._update_comparison_availability())
        filters_layout.addWidget(QLabel(_("Metric")))
        filters_layout.addWidget(self.metric_combo)

        filters_layout.addWidget(QLabel(_("Break down by")))
        self.breakdown_picker = _BreakdownPicker()
        self.breakdown_picker.changed.connect(self._on_breakdown_changed)
        filters_layout.addWidget(self.breakdown_picker)

        self.group_edit = QLineEdit()
        self.group_edit.setPlaceholderText(_("e.g. street, response"))
        self.group_edit.setToolTip(_("Comma-separated group-by dimensions (engine vocabulary)"))
        self.group_edit.textChanged.connect(self._on_group_text_changed)
        self.group_edit.setVisible(False)  # Technical vocabulary only.
        filters_layout.addWidget(self.group_edit)

    def _build_run_buttons(self, buttons_layout: QHBoxLayout, muted: str) -> None:  # pylint: disable=unused-argument
        """Run and Cancel: the two controls over the query's lifetime."""
        self.run_button = QLabel(_("▶ Run"))
        set_theme_ink(self._ink_sites, self.run_button, "text", "font-weight: bold; font-size: 14px;")
        self.run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_button.mousePressEvent = lambda _event: self.run_query()  # type: ignore[assignment]
        self.cancel_button = QLabel(_("■ Cancel"))
        set_theme_ink(self._ink_sites, self.cancel_button, "muted_text")
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.setVisible(False)
        self.cancel_button.mousePressEvent = lambda _event: self._cancel_query()  # type: ignore[assignment]
        self.compare_check = QCheckBox(_("Compare with the field"))
        self.compare_check.setToolTip(_("Run the same question twice -- yours and the field's -- side by side."))
        self.compare_check.toggled.connect(lambda _on: self._update_summary())
        buttons_layout.addWidget(self.run_button)
        buttons_layout.addWidget(self.cancel_button)
        buttons_layout.addWidget(self.compare_check)
        buttons_layout.addStretch()
        self._update_comparison_availability()

    def _open_help(self, topic: str = "research") -> None:
        """Open a user guide from the Help affordance (#334).

        Guarded: a missing document must log and do nothing, never raise into a
        window the user is working in.
        """
        try:
            from fpdb_3_legacy import help_links

            opened = help_links.open_help(topic)
        except Exception:  # intentional broad catch: Help must not break the pane
            log.exception("Could not open the help topic %r", topic)
            return
        if not opened:
            log.info("Help for %s is documented in docs/%s", topic, topic)

    def _build_preset_buttons(self, preset_layout: QHBoxLayout, muted: str) -> None:  # pylint: disable=unused-argument
        """Save/Delete beside the preset picker."""
        self.help_button = QLabel(_("?"))
        self.help_button.setToolTip(_("Open the Research Browser quick start"))
        self.help_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_theme_ink(self._ink_sites, self.help_button, "muted_text", "font-weight: bold;")
        self.help_button.mousePressEvent = lambda _event: self._open_help()  # type: ignore[assignment]
        preset_layout.addWidget(self.help_button)
        self.save_preset_button = QLabel(_("Save"))
        self.save_preset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_theme_ink(self._ink_sites, self.save_preset_button, "muted_text")
        self.save_preset_button.mousePressEvent = lambda _event: self._save_preset()  # type: ignore[assignment]
        self.delete_preset_button = QLabel(_("Delete"))
        self.delete_preset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_theme_ink(self._ink_sites, self.delete_preset_button, "muted_text")
        self.delete_preset_button.mousePressEvent = lambda _event: self._delete_preset()  # type: ignore[assignment]
        preset_layout.addWidget(self.save_preset_button)
        preset_layout.addWidget(self.delete_preset_button)

    def _build_results_pane(self, muted: str) -> QWidget:
        """Pane 2: the onboarding empty state, then the result table."""
        results_pane = QWidget()
        results_layout = QVBoxLayout(results_pane)
        results_layout.setContentsMargins(4, 0, 4, 0)

        self.empty_state = self._build_empty_state(muted)
        results_layout.addWidget(self.empty_state)

        self.sample_label = QLabel("")
        self.sample_label.setStyleSheet("font-weight: bold; font-size: 13px;")
        self.elapsed_label = QLabel("")
        set_theme_ink(self._ink_sites, self.elapsed_label, "muted_text", "font-size: 11px;")
        head = QHBoxLayout()
        head.addWidget(self.sample_label)
        head.addStretch()
        head.addWidget(self.elapsed_label)
        results_layout.addLayout(head)
        self._build_rule_versions_button(results_layout)

        # What the active view says in one line, and how to read it (#331).
        # Hidden until a view is chosen, so the landing state stays the plain
        # tab it was.
        self.view_note = QLabel("")
        self.view_note.setWordWrap(True)
        self.view_note.setStyleSheet("font-size: 12px;")
        self.view_note.setVisible(False)
        results_layout.addWidget(self.view_note)
        self.result_table = QTableWidget()
        install_table_export(self.result_table)
        install_cell_colors(self.result_table)
        self.result_table.setSortingEnabled(True)
        self.result_table.setAlternatingRowColors(True)
        self.result_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.result_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.result_table.verticalHeader().hide()
        self.result_table.itemDoubleClicked.connect(self._on_result_clicked)
        self.result_table.cellClicked.connect(self._show_row_group)

        # One page per shape of answer (#331): the table every view has always
        # had, then the grid, the composition and the money report. Each holds
        # its own widget, so switching a view backwards and forwards loses
        # nothing and reruns nothing.
        table_page = QWidget()
        table_layout = QVBoxLayout(table_page)
        table_layout.setContentsMargins(0, 0, 0, 0)
        self.draw_result_tabs = self._build_draw_result_tabs()
        table_layout.addWidget(self.draw_result_tabs)
        self.result_stack = QStackedWidget()
        self.result_stack.addWidget(table_page)
        self.range_grid = RangeGridWidget()
        self.range_grid.cell_activated.connect(self._load_cell_hands)
        self.result_stack.addWidget(self.range_grid)
        self.composition_view = CompositionWidget()
        self.result_stack.addWidget(self.composition_view)
        self.money_view = MoneyWidget()
        self.result_stack.addWidget(self.money_view)
        results_layout.addWidget(self.result_stack, 1)
        self.result_note = QLabel("")
        set_theme_ink(self._ink_sites, self.result_note, "muted_text", "font-size: 11px;")
        self.result_note.setWordWrap(True)
        results_layout.addWidget(self.result_note)
        return results_pane

    def _build_draw_result_tabs(self) -> QTabWidget:
        """Keep Draw Advantage rates and the pairwise matrix together."""
        tabs = QTabWidget()
        tabs.addTab(self.result_table, _("Rates"))
        matrix_page = QWidget()
        matrix_layout = QVBoxLayout(matrix_page)
        matrix_layout.setContentsMargins(0, 0, 0, 0)
        self.draw_matrix_detail_tabs = QTabWidget()
        pair_page = QWidget()
        pair_layout = QVBoxLayout(pair_page)
        pair_layout.setContentsMargins(0, 0, 0, 0)
        self.draw_matrix_table = QTableWidget()
        self.draw_matrix_table.setSortingEnabled(False)
        self.draw_matrix_table.setAlternatingRowColors(True)
        self.draw_matrix_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.draw_matrix_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.draw_matrix_table.itemDoubleClicked.connect(self._open_draw_matrix_hand)
        self.draw_matrix_table.verticalHeader().hide()
        install_table_export(self.draw_matrix_table)
        pair_layout.addWidget(self.draw_matrix_table)
        pair_layout.addLayout(self._draw_pair_navigation())
        self.draw_matrix_detail_tabs.addTab(pair_page, _("Pairwise cells"))
        summary_page = QWidget()
        summary_layout = QVBoxLayout(summary_page)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        self.draw_matrix_summary = QTableWidget()
        self.draw_matrix_summary.setColumnCount(7)
        self.draw_matrix_summary.setHorizontalHeaderLabels(
            [_("Variant"), _("Rule version"), _("Round"), _("Position"), _("Decisions"), _("Multiway outcomes"),
             _("Opening bets / choices")]
        )
        self.draw_matrix_summary.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.draw_matrix_summary.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.draw_matrix_summary.setAlternatingRowColors(True)
        self.draw_matrix_summary.setWordWrap(False)
        self.draw_matrix_summary.horizontalHeader().setStretchLastSection(True)
        self.draw_matrix_summary.verticalHeader().hide()
        install_table_export(self.draw_matrix_summary)
        summary_layout.addWidget(self.draw_matrix_summary)
        self.draw_matrix_detail_tabs.addTab(summary_page, _("Decision summary"))
        matrix_layout.addWidget(self.draw_matrix_detail_tabs)
        tabs.addTab(matrix_page, _("Player × opponent matrix"))
        tabs.setTabVisible(1, False)
        tabs.currentChanged.connect(self._on_draw_result_tab_changed)
        return tabs

    def _draw_pair_navigation(self) -> QHBoxLayout:
        pair_nav = QHBoxLayout()
        self.draw_pair_first = QPushButton(_("First page"))
        self.draw_pair_next = QPushButton(_("Next page"))
        self.draw_pair_first.clicked.connect(lambda: self._render_draw_matrix(self._last_result))
        self.draw_pair_next.clicked.connect(lambda: self._render_draw_matrix(self._last_result, advance=True))
        pair_nav.addWidget(self.draw_pair_first)
        pair_nav.addWidget(self.draw_pair_next)
        self.draw_pair_export = QPushButton(_("Export all pairs"))
        self.draw_pair_export.clicked.connect(
            lambda: self._draw_handle and _export_draw_snapshot(self, self._draw_handle, "pairs")
        )
        pair_nav.addWidget(self.draw_pair_export)
        pair_nav.addStretch()
        return pair_nav

    def _build_empty_state(self, muted: str) -> QWidget:  # pylint: disable=unused-argument
        """The first-open screen: what this is, and what to do next (#329)."""
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel(_("Ask a poker question"))
        title.setStyleSheet("font-weight: bold; font-size: 14px;")
        layout.addWidget(title)
        explanation = QLabel(
            _(
                "The Research Browser answers questions about the hands in your database. "
                "Pick a question below, change any value that should be different for you, "
                "then press Run. The sample size is always shown, and every row can be "
                "opened as the hands behind it.",
            ),
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)

        palette = get_theme_palette()
        self.stale_note = QLabel("")
        self.stale_note.setWordWrap(True)
        set_theme_ink(self._ink_sites, self.stale_note, "muted_text", "font-size: 11px;", palette=palette)
        self.stale_note.setVisible(False)
        layout.addWidget(self.stale_note)

        layout.addWidget(QLabel(_("Try one of these:")))
        self.example_container = QWidget()
        self.example_layout = QVBoxLayout(self.example_container)
        self.example_layout.setContentsMargins(8, 0, 0, 0)
        self.example_layout.setSpacing(2)
        layout.addWidget(self.example_container)

        self.advanced_link = QLabel(_("Show technical query controls"))
        set_theme_ink(self._ink_sites, self.advanced_link, "text", "text-decoration: underline;", palette=palette)
        self.advanced_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advanced_link.setToolTip(_("Show the engine's own filter names and free-text values."))
        self.advanced_link.mousePressEvent = lambda _event: self._open_advanced_mode()  # type: ignore[assignment]
        layout.addWidget(self.advanced_link)
        layout.addStretch()
        return panel

    def _build_hands_pane(self, muted: str) -> QWidget:  # pylint: disable=unused-argument
        """Pane 3: the hands behind the selected result row.

        Two pages, because a row from a comparison is not the same object as a
        row from a single-population answer. One population has one hand list;
        a comparison row has four, and the pane that shows them has to name
        each one rather than merge them (#366).
        """
        hands_pane = QWidget()
        hands_layout = QVBoxLayout(hands_pane)
        hands_layout.setContentsMargins(0, 0, 0, 0)
        self.hands_stack = QStackedWidget()

        single_page = QWidget()
        single_layout = QVBoxLayout(single_page)
        single_layout.setContentsMargins(4, 0, 0, 0)
        self.drill_title = QLabel(_("Matching hands"))
        set_theme_ink(self._ink_sites, self.drill_title, "muted_text", "font-weight: bold; font-size: 11px; text-transform: uppercase;")
        single_layout.addWidget(self.drill_title)
        self.drill_mode_combo = QComboBox()
        self.drill_mode_combo.addItems([_("All hands in the population"), _("Only the hands where the metric fired")])
        single_layout.addWidget(self.drill_mode_combo)
        self.drill_table = QTableWidget()
        install_cell_colors(self.drill_table)
        self.drill_table.setSortingEnabled(True)
        self.drill_table.setAlternatingRowColors(True)
        self.drill_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.drill_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.drill_table.verticalHeader().hide()
        self.drill_table.itemDoubleClicked.connect(self._open_hand)
        single_layout.addWidget(self.drill_table, 1)
        self.drill_note = QLabel(_("Double-click a result row to load its hands."))
        set_theme_ink(self._ink_sites, self.drill_note, "muted_text", "font-size: 11px;")
        self.drill_note.setWordWrap(True)
        single_layout.addWidget(self.drill_note)
        self.hands_stack.addWidget(single_page)

        self.source_hands = SourceHandsPane(self.db, self)
        self.source_hands.hand_activated.connect(lambda hand_id: self._open_in_replayer([hand_id]))
        self.hands_stack.addWidget(self.source_hands)

        hands_layout.addWidget(self.hands_stack, 1)
        return hands_pane

    def _add_default_filters(self) -> None:
        """The two filters almost every question starts with.

        ``hero`` starts at *Any*, so the default query covers the whole
        population instead of silently meaning "opponents only".

        ``game`` and ``limit`` are here because a database holds more than one
        of each: without them the first answer a reader ever sees averages
        Hold'em with Omaha and micro stakes with high ones, and says nothing
        about it (#355). Both start empty, so the default question is still the
        whole database -- but the control is on screen, with this database's own
        values in it, rather than waiting to be discovered.
        """
        for name in _DEFAULT_FILTERS:
            self._append_filter_row(self._spec(name))

    # -- mode and labels -----------------------------------------------------

    def _on_vocabulary_changed(self) -> None:
        """Rebuild the controls in the selected vocabulary, keeping the query."""
        expert = bool(self.vocabulary_combo.currentData())
        if expert == self._expert:
            return
        self._expert = expert
        captured = [(row.spec.name, row.value()) for row in self._filter_rows]
        for row in list(self._filter_rows):
            self._remove_filter_row(row)
        for name, value in captured:
            self._append_filter_row(self._spec(name))
            if value is not None:
                self._filter_rows[-1].set_value(value)
        self._fill_metric_combo()
        self.breakdown_picker.set_expert(expert)
        self.group_edit.setVisible(expert)
        self._fill_group_picker()
        self._fill_filter_picker()
        self._update_summary()

    def _open_advanced_mode(self) -> None:
        """The first-run shortcut into the engine's technical vocabulary."""
        self.vocabulary_combo.setCurrentIndex(self.vocabulary_combo.count() - 1)
        self._on_vocabulary_changed()

    def _expert_mode(self) -> bool:
        return self._expert

    # -- filter rows ---------------------------------------------------------

    def _fill_group_picker(self) -> None:
        """The filter groups, labelled in poker language when selected."""
        current = self.filter_group_combo.currentData()
        self.filter_group_combo.blockSignals(True)
        self.filter_group_combo.clear()
        for group in rb.FILTER_GROUPS:
            label = group if self._expert else rlabels.FILTER_GROUP_LABELS.get(group, group)
            self.filter_group_combo.addItem(label, group)
        if current:
            index = self.filter_group_combo.findData(current)
            if index >= 0:
                self.filter_group_combo.setCurrentIndex(index)
        self.filter_group_combo.blockSignals(False)

    def _fill_filter_picker(self) -> None:
        group = self.filter_group_combo.currentData() or self.filter_group_combo.currentText()
        self.filter_picker.clear()
        for spec in rb.FILTER_SPECS:
            if spec.group != group:
                continue
            if not self._expert and spec.expert_only:
                continue
            self.filter_picker.addItem(spec.name if self._expert else spec.label, spec)
        if self.filter_picker.count() and self.filter_picker.currentIndex() < 0:
            self.filter_picker.setCurrentIndex(0)

    def _add_picked_filter(self) -> None:
        spec = self.filter_picker.currentData()
        if spec is None:
            return
        # Re-read here and nowhere else: adding a filter is the moment a reader
        # wants this database's current values, and an import since the pane
        # opened would otherwise leave the list short (#355). A mode switch or a
        # preset load keeps the cached one, which costs nothing and is the same.
        self._spec_cache.pop(spec.name, None)
        self._append_filter_row(self._spec(spec.name))

    def _spec(self, name: str) -> rb.FilterSpec:
        """A filter's spec, with the values this database holds (#355).

        ``game``, ``limit``, ``currency`` and ``site`` ship with no choices, so
        they rendered as an empty box in which the reader had to guess that the
        stored token is ``omahahi``. The values are in the database; they are
        read once per pane and kept, because they only change on an import.
        """
        if name in self._spec_cache:
            return self._spec_cache[name]
        try:
            spec = rb.spec_for_database(self.db, name)
        except Exception:  # noqa: BLE001 - free text is a fallback, not a failure
            log.debug("Could not build the picker for filter %r", name, exc_info=True)
            spec = rb.filter_spec(name)
        self._spec_cache[name] = spec
        return spec

    def _append_filter_row(self, spec: rb.FilterSpec) -> None:
        row = _FilterRow(spec, expert=self._expert)
        row.changed.connect(self._on_filters_changed)
        row.removed.connect(self._remove_filter_row)
        self._filter_rows.append(row)
        self.filter_rows_layout.addWidget(row)

    def _remove_filter_row(self, row: _FilterRow) -> None:
        if row in self._filter_rows:
            self._filter_rows.remove(row)
            row.setParent(None)
            row.deleteLater()
            self._on_filters_changed()

    def _fill_metric_combo(self) -> None:
        """The metric, in the same vocabulary as everything beside it (#357).

        Half of every question is the metric, and it was the only control still
        offering engine names with poker labels -- ``ev_per_opportunity`` next to
        a filter called *Effective stack* and a breakdown called *Board
texture*. The label already existed; nothing called it. Technical names
        keeps the engine name, exactly as the filter picker does.
        """
        current = self.metric_combo.currentData() if self.metric_combo.count() else None
        self.metric_combo.blockSignals(True)
        try:
            self.metric_combo.clear()
            for name in KNOWN_METRICS:
                self.metric_combo.addItem(name if self._expert else rlabels.metric_label(name), name)
            self.metric_combo.addItem(_("Draw Advantage (rule coverage)"), _DRAW_ADVANTAGE_METRIC)
            self.metric_combo.addItem(_("Razz public decisions"), _RAZZ_PUBLIC_METRIC)
            self.metric_combo.addItem(_("NLHE opener 4-bet (explained)"), OPENER_FOUR_BET)
            self.metric_combo.addItem(_("NLHE opener fold to 3-bet (explained)"), OPENER_FOLD_TO_THREE_BET)
            if current is not None:
                self.set_metric(current)
        finally:
            self.metric_combo.blockSignals(False)

    def set_metric(self, name: str) -> None:
        """Select a metric by its engine name, whatever the control shows."""
        index = self.metric_combo.findData(name)
        if index >= 0:
            self.metric_combo.setCurrentIndex(index)

    def selected_metric(self) -> str:
        """The selected metric as the engine spells it."""
        return str(self.metric_combo.currentData() or "")

    def _update_comparison_availability(self) -> None:
        """Comparison is a rate view, so keep it off for non-frequency metrics."""
        self.compare_check.setEnabled(True)
        self.compare_check.setToolTip(_("Run the same question twice -- yours and the field's -- side by side."))

    def _forget_preset_numerator(self) -> None:
        """A hand-built question is the reader's own, numerator included.

        The carried numerator belongs to the preset it came from. Once the
        metric, the grouping or the filters have been changed by hand, keeping
        it would narrow a question nobody can see the narrowing of (#357).
        """
        self._numerator = {}

    def _invalidate_explanation(self):
        if self._worker is not None and self._explained_running_serial == self._query_serial:
            self._cancel_query()
        self._explained_running_serial = None
        self._discard_explanation_result()

    def _discard_explanation_result(self):
        if self._explanation_dialog is not None:
            self._explanation_dialog.close()
            self._explanation_dialog = None
        if self._explanation_handle is not None:
            self._explanation_handle.close()
            self._explanation_handle = None
        if isinstance(self._last_result, ExplanationHandle):
            self._last_result = None

    def _metric_changed(self):
        self._forget_preset_numerator()
        self._invalidate_explanation()

    def _on_filters_changed(self):
        """Cancel an obsolete explanation when its population changes."""
        self._forget_preset_numerator()
        self._invalidate_explanation()
        self._update_summary()

    # -- the breakdown -------------------------------------------------------

    def _on_group_text_changed(self) -> None:
        """The expert text field is the source; the picker mirrors it."""
        self._forget_preset_numerator()
        self._invalidate_explanation()
        parsed = [part.strip() for part in self.group_edit.text().split(",") if part.strip()]
        self._syncing_breakdown = True
        try:
            self.breakdown_picker.set_dimensions(parsed)
        finally:
            self._syncing_breakdown = False
        self._update_summary()

    def _on_breakdown_changed(self) -> None:
        """The picker changed: write the canonical dimension list back."""
        if self._syncing_breakdown:
            return
        self._forget_preset_numerator()
        self.group_edit.setText(", ".join(self.breakdown_picker.dimensions()))
        self._update_summary()

    def _update_summary(self) -> None:
        """Restate the active question in the language the controls use."""
        summary = rb.describe_preset(self.current_preset())
        if self._historical is not None:
            summary = _("Only hands that started before {cutoff} UTC. {summary}").format(
                cutoff=self._historical.cutoff_text, summary=summary,
            )
        self.summary_label.setText(summary)

    # -- the query -----------------------------------------------------------

    def current_preset(self) -> dict[str, Any]:
        """What the panes currently express, as engine vocabulary."""
        filters: dict[str, Any] = {}
        for row in self._filter_rows:
            value = row.value()
            if value is not None:
                filters[row.spec.name] = value
        group_by = tuple(
            part.strip() for part in self.group_edit.text().split(",") if part.strip()
        )
        preset: dict[str, Any] = {
            "metric": self.selected_metric(),
            "filters": filters,
            "group_by": group_by,
        }
        if self._numerator:
            preset["numerator"] = dict(self._numerator)
        if self._preset_cutoff is not None:
            preset["cutoff"] = dict(self._preset_cutoff)
        if self._historical is not None:
            # The replayed population and its cutoff win over the controls (#987).
            preset = bind_preset(preset, self._historical)
        return preset

    def run_query(self) -> None:  # noqa: C901 - one dispatch per kind of answer
        preset = self.current_preset()
        refusal = self._historical_refusal(preset)
        if refusal:
            QMessageBox.warning(self, _("Research browser"), refusal)
            return
        is_draw_advantage = preset["metric"] == _DRAW_ADVANTAGE_METRIC
        is_razz_public = preset["metric"] == _RAZZ_PUBLIC_METRIC
        is_explained = preset["metric"] in VERSIONS
        group_by = preset["group_by"]
        unknown = [name for name in group_by if name not in DIMENSIONS]
        if unknown:
            QMessageBox.warning(
                self,
                _("Research browser"),
                _("Unknown group-by dimension(s): {names}. Known: {known}.").format(
                    names=", ".join(unknown), known=", ".join(sorted(DIMENSIONS)),
                ),
            )
            return
        try:
            rb.validate_preset(
                {**preset, "metric": "opportunities", "numerator": {}} if (is_draw_advantage or is_razz_public or is_explained) else preset
            )
            if is_explained and (group_by or self.compare_check.isChecked() or preset.get("numerator")):
                raise ValueError(_("Explained opener rates do not support group-by, numerator or comparison."))
            if is_razz_public and (group_by or self.compare_check.isChecked()):
                raise ValueError(_("Razz public decisions do not support group-by or population comparison."))
            if is_draw_advantage and group_by:
                raise ValueError(_("Draw Advantage uses per-variant rows; clear group-by."))
            if is_draw_advantage and self.compare_check.isChecked():
                raise ValueError(_("Draw Advantage does not support population comparison."))
        except ValueError as exc:
            QMessageBox.warning(self, _("Research browser"), str(exc))
            return
        spec = self._active_view
        # The view decides *which queries* answer the question; the controls
        # decide the population they run over. Remembering the population here
        # -- once, off the event loop's critical path -- is what lets a grid
        # cell or a result row drill into the same hands the answer counted.
        if is_draw_advantage or is_razz_public or is_explained:
            self._current_query = rb.preset_to_query(
                {**preset, "metric": "opportunities", "group_by": (), "numerator": {}}
            )
        elif spec is None or spec.kind == rviews.TABLE:
            self._current_query = rb.preset_to_query(preset)
        else:
            # ``replace_filters``: the builder was filled from the view and is
            # now the whole truth. Merging the view's own filters back in would
            # undo a filter the user deleted, and the summary above the table --
            # which reads those same controls -- would describe another query.
            self._current_query = rviews.query(spec, preset["filters"], replace_filters=True)
        if self.compare_check.isChecked():
            # The comparison replaces the view, so the population a row drills
            # into is the preset's own -- the query ``run_comparison`` runs
            # twice -- and not the shaped view's.
            self._current_query = rb.preset_to_query(preset)
        if "cutoff" in preset and self._current_query is not None:
            # A view's query is built from the filters only; its drill-down and
            # source hands read this one, so the cutoff goes on it as a field.
            self._current_query = replace(self._current_query, cutoff=rb.cutoff_from_preset(preset["cutoff"]))
        self._explained_running_serial = self._query_serial + 1 if is_explained else None
        self._start_task(self._task_for(preset))

    def _task_for(self, preset: dict[str, Any]) -> Any:  # pylint: disable=too-many-return-statements
        """The work the active view needs, as one callable for the worker."""
        spec = self._active_view
        filters = dict(preset["filters"])
        if preset["metric"] in VERSIONS:
            return lambda db: ExplanationHandle(
                db, filters, preset["metric"], cancelled=lambda: QThread.currentThread().isInterruptionRequested()
            )
        if preset["metric"] == _DRAW_ADVANTAGE_METRIC:
            return lambda db: DrawResearchHandle(
                db, filters, cancelled=lambda: QThread.currentThread().isInterruptionRequested()
            )
        if preset["metric"] == _RAZZ_PUBLIC_METRIC:
            return lambda db: run_razz_research(db, filters)
        if self.compare_check.isChecked():
            # A comparison is the same question asked of two populations, so it
            # replaces the view rather than decorating one: the grid, the
            # composition and the money report each answer one population by
            # construction (#357).
            return lambda db: rb.run_comparison(db, preset)
        if spec is None or spec.kind == rviews.TABLE:
            return lambda db: rb.execute_preset(db, preset)
        if spec.kind == rviews.GRID:
            return lambda db: rviews.range_matrix(db, spec, extra_filters=filters, replace_filters=True)
        if spec.kind == rviews.COMPOSITION:
            return lambda db: rviews.hand_composition(db, spec, extra_filters=filters, replace_filters=True)
        if spec.kind == rviews.MONEY:
            return lambda db: rviews.money_report(db, spec, extra_filters=filters, replace_filters=True)
        if spec.kind == rviews.REFERENCE:
            # The reference view pairs the measured rate with the arithmetic a
            # pure bluff would need, and the pairing is the answer: running it as
            # an ordinary preset would show the first half only (#1060 review).
            return lambda db: rviews.sizing_reference(db, spec, extra_filters=filters, replace_filters=True)
        # The hands view is not a question of its own: it is every hand the
        # controls' query selects, which is the ungrouped form of it.
        return lambda db: rb.execute_preset(db, {**preset, "group_by": ()})

    def _start_task(self, task: Any) -> None:
        # Replacing a query invalidates its serial and requests cooperative
        # cancellation. The worker owns its DB call and may only stop after
        # that call returns, so keep it alive until then.
        self._discard_explanation_result()
        if self._worker is not None:
            self._retire_worker(self._worker)
            self._worker = None
        self._query_serial += 1
        # In stacked mode the filters pane is about to stop being useful: make
        # the running state and eventual answer visible without requiring a
        # second manual tab switch.
        self.pane_switcher.set_active(1)
        self.cancel_button.setVisible(True)
        self._has_run = True
        self.empty_state.setVisible(False)
        self.sample_label.setText(_("Running…"))
        self.result_note.setText("")
        self.rule_versions_button.setEnabled(False)
        worker = _QueryWorker(self.db, self._with_scope(task), self._query_serial, self)
        worker.finished_ok.connect(self._on_query_done)
        worker.failed.connect(self._on_query_failed)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _with_scope(self, task: Any) -> Any:
        """The view's work and the population's scope, on the same worker (#355).

        The scope costs one grouped query. It runs beside the answer rather
        than on the UI thread, because a warning is not worth a frozen window.
        """
        query = self._current_query

        def _run(db: Any) -> tuple[Any, Any]:
            result = task(db)
            try:
                scope = rb.population_scope(db, query)
                try:
                    scope = replace(scope, stored_rules=stored_rule_statuses(db))
                except Exception:  # noqa: BLE001 - metadata failure must remain visible as unavailable
                    log.debug("Could not read stored statistical rule versions", exc_info=True)
                return result, scope
            except Exception:
                _close_draw_result(result)
                raise

        return _run

    def _cancel_query(self) -> None:
        """Stop waiting and discard the result after the current DB call."""
        self._query_serial += 1
        self.cancel_button.setVisible(False)
        self.sample_label.setText("")
        self.result_note.setText(_("Query cancelled."))
        if self._worker is not None:
            self._retire_worker(self._worker)
            self._worker = None

    def _retire_worker(self, worker: QThread) -> None:
        """Request cancellation while retaining ownership of an in-flight thread."""
        worker.requestInterruption()
        self._retired_workers = live_workers(self._retired_workers)
        if worker not in self._retired_workers:
            self._retired_workers.append(worker)

    def _on_query_done(self, result: Any, serial: int) -> None:
        """A finished query: render it, unless a newer query superseded it.

        ``_serial`` is the emitting worker's number, delivered with the result
        (the argument Qt drops when the slot is invoked through a wrapper).
        The freshness check therefore reads the serial off the worker object,
        which cannot drift, and falls back to the delivered one.
        """
        if serial != self._query_serial:
            _close_draw_result(result)
            return  # A stale result never replaces a newer query.
        if self._worker is None or self._worker.serial != serial:
            _close_draw_result(result)
            return
        self.pane_switcher.set_active(1)
        self.cancel_button.setVisible(False)
        self._worker = None
        self._explained_running_serial = None
        payload, self._scope = result
        self.rule_versions_button.setEnabled(self._scope is not None)
        if self._explanation_dialog is not None:
            self._explanation_dialog.close()
            self._explanation_dialog = None
        if self._explanation_handle is not None:
            self._explanation_handle.close()
            self._explanation_handle = None
        if isinstance(payload, ExplanationHandle):
            self._explanation_handle = payload
        if self._draw_handle is not None:
            self._draw_handle.close()
            self._draw_handle = None
        if isinstance(payload, DrawResearchHandle):
            self._draw_handle = payload
            payload = payload.snapshot.summary
        self._render(payload)
        self._append_scope_note()

    def _on_query_failed(self, message: str, serial: int) -> None:
        if serial != self._query_serial:
            return
        self.pane_switcher.set_active(1)
        self.cancel_button.setVisible(False)
        if self._worker is not None and self._worker.serial == serial:
            self._worker = None
        self.sample_label.setText("")
        self.result_note.setText(message)
        self.view_note.setVisible(False)

    # -- views ---------------------------------------------------------------

    def on_view_changed(self) -> None:
        """A view was chosen: load its question into the controls, then run it.

        A view is a starting point rather than a mode. Choosing one fills the
        controls with the question it asks, and everything below stays
        editable, so "fold to a three-bet for this one player" is the shipped
        view plus one value -- not a second feature.
        """
        view_id = self.view_combo.currentData()
        if view_id is None:
            self._active_view = None
            self.view_question.setText("")
            self.view_note.setVisible(False)
            # Leaving a shaped view with a task outstanding: the answer on its
            # way is a grid, a composition or a money report, and the table
            # renderer would read attributes those objects do not have. The
            # check is for a pending worker rather than a *running* one -- a
            # thread that has finished but whose result has not been delivered
            # yet is exactly the case that would still be rendered.
            if self._worker is not None:
                self._cancel_query()
            return
        spec = rviews.view(str(view_id))
        self._active_view = spec
        self.view_question.setText(f"{spec.question}\n{spec.how_to_read}")
        if spec.kind == rviews.HANDS:
            # The hands view is the drill-down, so it needs no question of its
            # own: it shows every hand the controls already select.
            self.run_query()
            return
        self._fill_builder(rviews.preset(spec))
        self.run_query()

    def _load_cell_hands(self, label: str) -> None:
        """A grid cell asked for its hands: the drill-down, narrowed by class."""
        if self._current_query is None:
            return
        self.pane_switcher.set_active(2)
        self._load_drill({"starting_hand": label})

    # -- rendering -----------------------------------------------------------

    def _render(self, result: Any) -> None:
        """Draw a finished task in the presentation its view asks for."""
        self.sample_label.setToolTip("")
        if isinstance(result, ExplanationHandle):
            self._render_explanation(result)
            return
        if isinstance(result, RazzResearchReport):
            self._render_razz_public(result)
            return
        if isinstance(result, DrawAdvantageResearchReport):
            self._render_draw_advantage(result)
            return
        self.draw_result_tabs.setTabVisible(1, False)
        self.draw_result_tabs.setCurrentIndex(0)
        if isinstance(result, rb.Comparison):
            self._render_comparison(result)
            return
        spec = self._active_view
        kind = spec.kind if spec is not None else rviews.TABLE
        if kind == rviews.GRID and spec is not None:
            self._render_range(result, spec)
        elif kind == rviews.COMPOSITION and spec is not None:
            self._render_composition(result)
        elif kind == rviews.MONEY and spec is not None:
            self._render_money(result)
        elif kind == rviews.REFERENCE and spec is not None:
            self._render_sizing_reference(result)
        else:
            self._render_result(result)
            if spec is not None:
                self._show_view_summary(spec)

    def _render_explanation(self, handle):
        self.result_stack.setCurrentIndex(0)
        self.draw_result_tabs.setTabVisible(1, False)
        self.draw_result_tabs.setCurrentIndex(0)
        self._last_result = handle
        self._has_run = True
        self.empty_state.setVisible(False)
        self.sample_label.setText(
            f"{handle.hands} " + _("Hands") + f" · {handle.candidates} " + _("Decisions")
        )
        self.elapsed_label.setText("")
        self.result_table.setRowCount(1)
        self.result_table.setColumnCount(6)
        self.result_table.setHorizontalHeaderLabels([
            _("Measure"), _("Rate"), _("Events / opportunities"), _("Excluded"), _("Unknown"), _("Unsupported"),
        ])
        rate = "—" if handle.rate is None else f"{handle.rate:.2%}"
        label = {OPENER_FOUR_BET: _("NLHE opener 4-bet (explained)"),
                 OPENER_FOLD_TO_THREE_BET: _("NLHE opener fold to 3-bet (explained)")}[handle.metric]
        for column, value in enumerate((label, rate, f"{handle.numerator} / {handle.counts['eligible']}",
                                        handle.counts["excluded"], handle.counts["unknown"],
                                        handle.counts["unsupported"])):
            self.result_table.setItem(0, column, QTableWidgetItem(str(value)))
        self.result_table.resizeColumnsToContents()
        self.result_note.setText(_("Double-click the rate to inspect its decisions."))

    def _render_razz_public(self, report: RazzResearchReport) -> None:
        """Show public Razz observations and their unknown legal coverage."""
        self.result_stack.setCurrentIndex(0)
        self.draw_result_tabs.setTabVisible(1, False)
        self.draw_result_tabs.setCurrentIndex(0)
        self._last_result = report
        self._has_run = True
        self.empty_state.setVisible(False)
        self.sample_label.setText(
            _("Razz: {hands} candidate hands, {missing} unavailable").format(
                hands=report.candidate_hands, missing=report.unavailable_hands
            )
        )
        self.sample_label.setToolTip(
            ", ".join(f"{reason}: {count}" for reason, count in sorted(report.exclusions.items()))
        )
        self.elapsed_label.setText("")
        headers = (_("Measure"), _("Pot"), _("Door rank"), _("Door relation"), _("Low doors behind"),
                   _("Bring-in rank"), _("Rate"), _("Events / opportunities"), _("Unknown"))
        self.result_table.setRowCount(len(report.rates))
        self.result_table.setColumnCount(len(headers))
        self.result_table.setHorizontalHeaderLabels(headers)
        sorting = self.result_table.isSortingEnabled()
        self.result_table.setSortingEnabled(False)
        for index, (key, rate) in enumerate(report.rates.items()):
            metric, pot, door, relation, behind, bring_in = key
            cells = (metric, pot, str(door or "—"), relation or "—",
                     "3+" if behind == 3 else str(behind) if behind is not None else "—",
                     str(bring_in or "—"), "—" if rate.value is None else f"{rate.value:.1%}",
                     f"{rate.numerator} / {rate.denominator}", str(rate.unknown))
            for col, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, key)
                self.result_table.setItem(index, col, item)
        self.result_table.setSortingEnabled(sorting)
        self.result_table.resizeColumnsToContents()
        self.result_note.setText(
            _("Double-click a row to inspect its decisions. Rates require verified room rules. Unknown rights do not count as zero.")
        )

    def _open_razz_detail(self, item: QTableWidgetItem) -> None:
        report = self._last_result
        first = self.result_table.item(item.row(), 0)
        if not isinstance(report, RazzResearchReport) or first is None:
            return
        key = first.data(Qt.ItemDataRole.UserRole)
        rows = [row for row in report.ledger if razz_rate_key(row) == key]
        lines = [
            f"{row.site or 'Unknown site'} {row.hand_id} · DB {row.database_hand_id} · "
            f"{row.player} · #{row.action_no} · {row.action} · "
            f"{row.reason or ('eligible' if row.eligible else 'excluded')}"
            for row in rows[:100]
        ]
        if len(rows) > 100:
            lines.append(_("Showing the first 100 of {count} decisions.").format(count=len(rows)))
        QMessageBox.information(self, _("Razz decision detail"), "\n".join(lines))

    def _render_draw_advantage(self, report: DrawAdvantageResearchReport) -> None:
        """Render draw rates with their eligibility and evidence coverage."""
        self.result_stack.setCurrentIndex(0)
        candidate_hands = report.coverage.get("candidate_hands", 0)
        self.draw_result_tabs.setTabVisible(1, candidate_hands > 0)
        self.draw_result_tabs.setCurrentIndex(0)
        self._last_result = report
        self._has_run = True
        self.empty_state.setVisible(False)
        self.sample_label.setText(
            _("No matching Triple Draw hands. Adjust the player, game, or date filters.")
            if candidate_hands == 0
            else _("{count} candidate hands; {known} known opening-bet opportunities; {unknown} opening-bet unknown").format(
                count=candidate_hands,
                known=report.coverage.get("opening_advantage_known", 0),
                unknown=report.coverage.get("opening_advantage_unknown", 0),
            )
        )
        self.elapsed_label.setText("")
        headers = (
            _("Variant"), _("Rule version"), _("Round"), _("Measure"), _("State"), _("Rate"),
            _("Events / opportunities"), _("Unknown"), _("Unsupported"),
        )
        rates = report.rates + report.transition_rate_rows
        self.result_table.setRowCount(len(rates))
        self.result_table.setColumnCount(len(headers))
        self.result_table.setHorizontalHeaderLabels(headers)
        sorting_enabled = self.result_table.isSortingEnabled()
        self.result_table.setSortingEnabled(False)
        for row_index, rate in enumerate(rates):
            cells = (
                rate.variant,
                getattr(rate, "rule_version", "unknown"),
                str(getattr(rate, "draw_number", "—")),
                rate.metric.replace("_", " "),
                rate.state.upper(),
                "—" if rate.rate is None else f"{rate.rate * 100:.1f}%",
                f"{rate.numerator} / {rate.denominator}",
                str(rate.unknown),
                str(rate.unsupported),
            )
            for column_index, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if column_index == 0:
                    item.setData(_DRAW_RATE_ROLE, rate)
                if column_index >= 5:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.result_table.setItem(row_index, column_index, item)
        self.result_table.setSortingEnabled(sorting_enabled)
        self.result_table.resizeColumnsToContents()
        self._render_draw_matrix(report)
        self.result_note.setText(
            _("No matching Triple Draw hands were found.")
            if candidate_hands == 0
            else _("Double-click a rate for its decision ledger. Rates require proven legal opportunities; missing room/cap rules remain UNKNOWN, and an em dash is not 0%.")
        )

    def _draw_pair_cells(self, matrix_rows, advance):
        handle = getattr(self, "_draw_handle", None)
        if handle is not None:
            page = handle.snapshot.page("pairs", 127, self._draw_pair_cursor if advance else None)
            self._draw_pair_cursor = page.next_cursor
            self.draw_pair_first.setEnabled(advance)
            self.draw_pair_next.setEnabled(page.next_cursor is not None)
            self.draw_pair_export.setEnabled(True)
            return [(cell, cell) for cell in page.rows]
        if hasattr(self, "draw_pair_first"):
            self.draw_pair_first.setEnabled(False)
            self.draw_pair_next.setEnabled(False)
            self.draw_pair_export.setEnabled(False)
        return [(row, cell) for row in matrix_rows for cell in row.get("pairwise_cells", ())]

    def _render_draw_matrix(self, report: DrawAdvantageResearchReport, *, advance: bool = False) -> None:
        """Render exact pair cells and one-per-decision multiway summaries."""
        sorting_enabled = self.draw_matrix_table.isSortingEnabled()
        self.draw_matrix_table.setSortingEnabled(False)
        columns = (
            _("Variant"), _("Rule version"), _("Round"), _("Position"), _("Decision ID"),
            _("Site"), _("Hand ID"), _("Player"), _("Opponent"), _("Hero drew"), _("Opponent drew"),
            _("Pair outcome"),
        )
        matrix_rows = tuple(getattr(report, "draw_matrix", ()))
        pair_cells = GuiResearchBrowser._draw_pair_cells(self, matrix_rows, advance)
        self.draw_matrix_table.setColumnCount(len(columns))
        self.draw_matrix_table.setHorizontalHeaderLabels(columns)
        self.draw_matrix_table.setRowCount(len(pair_cells))
        for row_index, (matrix_row, cell) in enumerate(pair_cells):
            decision_id = cell.get("decision_id") or ()
            values = (
                matrix_row.get("variant", ""),
                matrix_row.get("rule_version", "unknown"),
                str(matrix_row.get("draw_number", "—")),
                (
                    rlabels.value_label("position", matrix_row["position"])
                    if matrix_row.get("position") is not None
                    else _("unknown")
                ),
                str(tuple(decision_id)),
                str(cell.get("site_name", cell.get("site_id", ""))),
                str(cell.get("hand_id", "")),
                str(cell.get("player_id", "")),
                str(cell.get("opponent_id", "")),
                str(cell.get("hero_count", "unknown")),
                str(cell.get("opponent_count", "unknown")),
                str(cell.get("outcome", "unknown")).replace("_", " "),
            )
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column_index == 6:
                    # The visible site hand number is not a Hands primary key.
                    # Keep source identity attached to the row for replay and
                    # retain all attribution fields for inspection.
                    item.setData(_DRAW_SOURCE_ROLE, dict(cell))
                self.draw_matrix_table.setItem(row_index, column_index, item)
        widths = (90, 200, 50, 65, 200, 110, 100, 80, 110, 80, 100, 120)
        header = self.draw_matrix_table.horizontalHeader()
        for column, width in enumerate(widths):
            # Translated headers can be wider than their English counterparts.
            width = max(width, header.sectionSizeHint(column) + 8)
            if column in (1, 4, 6, 7, 8):
                # Keep rule versions and decision, hand and player identities readable.
                width = max(width, self.draw_matrix_table.sizeHintForColumn(column) + 8)
            self.draw_matrix_table.setColumnWidth(column, width)

        self.draw_matrix_summary.setRowCount(len(matrix_rows))
        for row_index, matrix_row in enumerate(matrix_rows):
            categories = matrix_row.get("multiway_counts", {})
            category_labels = {
                "equal_to_all": _("equal"),
                "mixed_better_and_worse": _("mixed"),
                "partial_tie_and_fewer_than_rest": _("tie + fewer"),
                "partial_tie_and_more_than_rest": _("tie + more"),
                "strictly_fewer_than_all": _("fewer"),
                "strictly_more_than_all": _("more"),
            }
            counts = ", ".join(
                f"{category_labels.get(name, name)}: {count}"
                for name, count in sorted(categories.items())
            ) or _("no opponents")
            opening_rates = matrix_row.get("multiway_opening_rates", {})
            opening_counts = ", ".join(
                f"{category_labels.get(name, name)}: {rate['numerator']}/{rate['denominator']}"
                for name, rate in sorted(opening_rates.items()) if rate["denominator"]
            ) or "—"
            rule_version = matrix_row.get("rule_version", "unknown")
            short_rule_version = (
                f"PokerStars {matrix_row.get('variant', '')} FL ring {rule_version.rsplit('-', 1)[-1]}"
                if rule_version.startswith("pokerstars-com-")
                else rule_version
            )
            summary_values = (
                matrix_row.get("variant", ""),
                short_rule_version,
                str(matrix_row.get("draw_number", "—")),
                (
                    rlabels.value_label("position", matrix_row["position"])
                    if matrix_row.get("position") is not None
                    else _("unknown")
                ),
                str(matrix_row.get("decision_count", 0)),
                counts,
                opening_counts,
            )
            exclusions = matrix_row.get("multiway_opening_exclusions", {})
            unknown_label = _("unknown")
            tooltips = {
                1: rule_version,
                5: ", ".join(f"{name}: {count}" for name, count in sorted(categories.items())),
                6: "\n".join(
                    [f"{name}: {rate['numerator']}/{rate['denominator']}, "
                     f"{unknown_label}: {rate['unknown']}" for name, rate in sorted(opening_rates.items())]
                    + [f"{name}: {count}" for name, count in sorted(exclusions.items())]
                ),
            }
            for column_index, value in enumerate(summary_values):
                item = QTableWidgetItem(str(value))
                if column_index in tooltips:
                    item.setToolTip(tooltips[column_index])
                self.draw_matrix_summary.setItem(row_index, column_index, item)
        # Size translated headers and rule names after populating the table.
        self.draw_matrix_summary.resizeColumnsToContents()
        self.draw_matrix_table.setSortingEnabled(sorting_enabled)

    def _on_draw_result_tab_changed(self, index: int) -> None:
        if index == 1:
            self.result_note.setText(
                _("Pairwise rows retain one cell per opponent. Multiway totals count one result per player decision; double-click a row to open its hand in the replayer.")
            )

    def _open_draw_matrix_hand(self, item: QTableWidgetItem) -> None:
        source_item = self.draw_matrix_table.item(item.row(), 6)
        source = source_item.data(_DRAW_SOURCE_ROLE) if source_item is not None else None
        reference = reference_from_row(source, surface="matrix") if isinstance(source, dict) else None
        if reference is None or not self._open_in_replayer([reference.database_hand_id], decision=reference):
            self.result_note.setText(_("Decision ID") + " — " + _("Unavailable"))
        else:
            self.result_note.setText(_("Double-click a row to open its source hand in the replayer."))

    def _open_draw_decision_detail(self, rate: Any) -> None:
        """Show exact counted/unknown decisions for the selected rate slice."""
        report = self._last_result
        if not isinstance(report, DrawAdvantageResearchReport):
            return
        rule_version = getattr(rate, "rule_version", "unknown")
        draw_number = getattr(rate, "draw_number", None)
        handle = getattr(self, "_draw_handle", None)
        if handle is not None:
            kind = "decisions" if rate.metric in DRAW_METRICS else "transition_details"
            selection = {"variant": rate.variant, "rule_version": rule_version,
                         "draw_number": draw_number, "metric": rate.metric}
            if self.drill_mode_combo.currentIndex() == 1:
                selection["numerator"] = True

            def load_page(cursor):
                if handle._closed:
                    return None
                return handle.snapshot.page(kind, 127, cursor, selection=selection)

            dialog = _DrawDecisionLedgerDialog(
                self, rate, (), page_loader=load_page,
                export_all=lambda: _export_draw_snapshot(self, handle, kind, selection),
            )
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.show()
            return
        ledger = report.decision_ledger if rate.metric in DRAW_METRICS else report.transition_details
        rows = [
            detail for detail in ledger
            if detail.get("variant") == rate.variant
            and detail.get("rule_version", "unknown") == rule_version
            and detail.get("draw_number") == draw_number
            and detail.get("metric") == rate.metric
        ]
        if self.drill_mode_combo.currentIndex() == 1:
            rows = [detail for detail in rows if detail.get("numerator") is True]
        dialog = _DrawDecisionLedgerDialog(self, rate, rows)
        # A modal dialog prevents interaction with the separate Replayer window.
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()

    def _render_comparison(self, comparison: Any) -> None:
        """Your number beside the field's, and the gap between them (#357).

        The gap is the column that makes the rest actionable: a frequency alone
        is a measurement, and the reason this pane could not answer "am I
        3-betting enough" was that it had no second number to answer it with.

        A side with no sample prints nothing rather than 0%: no decisions is not
        a frequency of zero, and a gap against nothing is not a small gap.
        """
        self.result_stack.setCurrentIndex(0)
        self._has_run = True
        self.empty_state.setVisible(False)
        self._last_result = comparison
        # A comparison row contains two populations -- which is a reason to
        # show both, not a reason to show neither. The row's query is kept so
        # double-clicking it opens the hero and field hands side by side,
        # instead of asking the reader to rerun the question (#366).
        self.hands_stack.setCurrentWidget(self.source_hands)
        self.source_hands.clear(
            _("Double-click a row to see your hands and the field's, side by side."),
        )
        headings = [rlabels.dimension_label(name) for name in comparison.group_by]
        measure_unit = " (%)" if comparison.frequency or comparison.unit == "bp" else " (¢)" if comparison.unit == "cents" else ""
        gap_unit = " (pp)" if comparison.frequency or comparison.unit == "bp" else " (¢)" if comparison.unit == "cents" else ""
        sample_unit = "actions / decisions" if comparison.frequency else "decisions"
        headings += [
            _("You") + measure_unit,
            _("Your sample") + f" ({sample_unit})",
            _("Field") + measure_unit,
            _("Field sample") + f" ({sample_unit})",
            _("Gap") + gap_unit,
        ]
        self.result_table.setRowCount(len(comparison.rows))
        self.result_table.setColumnCount(len(headings))
        self.result_table.setHorizontalHeaderLabels(headings)
        for column, heading in enumerate(headings):
            header_item = self.result_table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setToolTip(heading)

        for r, row in enumerate(comparison.rows):
            cells = [rb.value_label(name, row.group.get(name)) for name in comparison.group_by]
            cells += [
                _comparison_measure_text(row.hero_measure, comparison.unit, comparison.frequency),
                (
                    f"{row.hero_actions}/{row.hero_opportunities}"
                    if comparison.frequency
                    else str(row.hero_opportunities)
                ),
                _comparison_measure_text(row.field_measure, comparison.unit, comparison.frequency),
                (
                    f"{row.field_actions}/{row.field_opportunities}"
                    if comparison.frequency
                    else str(row.field_opportunities)
                ),
                _comparison_gap_text(row.gap, comparison.unit, comparison.frequency),
            ]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c >= len(comparison.group_by):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    if c == len(comparison.group_by):
                        style_signed_measure(
                            item, "comparison_value", row.hero_measure, unit=comparison.unit, metric=comparison.metric
                        )
                    elif c == len(comparison.group_by) + 2:
                        style_signed_measure(
                            item, "comparison_value", row.field_measure, unit=comparison.unit, metric=comparison.metric
                        )
                    elif c == len(comparison.group_by) + 4:
                        style_signed_measure(item, "gap", row.gap)
                else:
                    item.setData(Qt.ItemDataRole.UserRole, dict(row.group))
                if c == 0:
                    # Carried on the item rather than looked up by row number:
                    # this table sorts, so a visual index stops naming the row
                    # it was drawn from as soon as a header is clicked.
                    item.setData(_COMPARISON_ROW_ROLE, row)
                self.result_table.setItem(r, c, item)
        self.result_table.resizeColumnsToContents()
        total = comparison.hero_total
        self.sample_label.setText(
            _("{hero} decisions of yours, {field} of the field's").format(
                hero=total.hero_opportunities, field=total.field_opportunities,
            ),
        )
        self.elapsed_label.setText("")
        self.view_note.setVisible(False)
        self.result_note.setText(
            self._note_when_empty(
                total.hero_opportunities + total.field_opportunities,
                _("No matching hands were found for either population.")
                if not total.hero_opportunities and not total.field_opportunities
                else _("A gap is only as good as the smaller of the two samples beside it."),
            ),
        )

    def _analytics_not_built_note(self) -> str:
        """Why an empty answer may not mean an empty database (#351).

        A database imported before the analytics layers existed holds its hands
        and its actions but none of the rows derived from them, and every
        question then answers "0 decisions" -- which reads as "you have no such
        hands" rather than "this database cannot answer anything yet". The
        difference is recorded in the analytics meta table, so it can simply be
        asked rather than guessed at.
        """
        db = getattr(self, "db", None)
        if db is None:
            return ""
        try:
            from fpdb_3_legacy.analytics_lifecycle import subsystem_statuses

            statuses = subsystem_statuses(db)
        except Exception:  # noqa: BLE001 - a note must never cost a result its display
            log.debug("Could not read the analytics subsystem status", exc_info=True)
            return ""

        # Named rather than summarised, and never claimed to explain *this*
        # zero: one stale subsystem the question does not read would otherwise
        # tell a reader their perfectly legitimate empty answer is a fault.
        never = [name for name, status in statuses.items() if status.recorded_version == 0 and status.is_stale]
        older = [
            name
            for name, status in statuses.items()
            if 0 < status.recorded_version < status.code_version
        ]
        if never:
            return _(
                "The analytics data for {names} has never been built. A question that reads it "
                "answers zero until it is: Database -> Rebuild Analytics Data.",
            ).format(names=", ".join(never))
        if older:
            return _(
                "The analytics data for {names} was derived by older rules, so a question that "
                "reads it may answer zero: Database -> Rebuild Analytics Data.",
            ).format(names=", ".join(older))
        return ""

    def _append_scope_note(self) -> None:
        """Say when an answer averages populations that should be asked apart.

        Appended to whatever note the view already wrote, so every view carries
        it: a mixture is a property of the question, not of the shape the
        answer is drawn in (#355).
        """
        scope = getattr(self, "_scope", None)
        warning = scope.describe() if scope is not None else ""
        if not warning:
            return
        existing = self.result_note.text()
        self.result_note.setText(f"{existing}  {warning}" if existing else warning)

    def _build_rule_versions_button(self, layout: QVBoxLayout) -> None:
        self.rule_versions_button = QPushButton(_("Stored counter versions"))
        self.rule_versions_button.setToolTip(_("Run a query to inspect stored counter versions."))
        self.rule_versions_button.setEnabled(False)
        self.rule_versions_button.clicked.connect(self._show_rule_versions)
        layout.addWidget(self.rule_versions_button, 0, Qt.AlignmentFlag.AlignLeft)

    def _show_rule_versions(self) -> None:
        """Explain database-wide stored counter versions from the last query."""
        statuses = getattr(self._scope, "stored_rules", None)
        states = {
            "current": _("Current version"), "older": _("Older version"), "newer": _("Newer version"),
            "unknown": _("Unknown version"), "invalid": _("Invalid version"),
        }
        lines = [
            f"{status.name}  ·  {states[status.state]}  ·  "
            + _("Stored {recorded}, supported {expected}").format(
                recorded=status.recorded if status.recorded is not None else "—", expected=status.expected
            )
            for status in (statuses or ())
        ]
        message = QMessageBox(self)
        message.setWindowTitle(_("Stored counter versions"))
        message.setTextFormat(Qt.TextFormat.PlainText)
        message.setText((
            _("These versions describe stored historical counters across the database. "
              "Research queries based on action events use their own rules. "
              "Unknown or different versions cannot certify stored counters as current.")
            + "\n\n" + "\n".join(lines)
        ) if statuses else _("Stored counter versions are unavailable."))
        message.setStandardButtons(QMessageBox.StandardButton.Ok)
        message.exec()

    def _note_when_empty(self, total: Any, default: str = "") -> str:
        """The note under an answer, saying the one thing a zero cannot say.

        Used by every view rather than by the table alone: a range grid, a
        composition and a money report all answer zero on an unbuilt database,
        and a reader who lands on one of the other three would be told nothing.
        """
        if total:
            return default
        warning = self._analytics_not_built_note()
        return warning or default

    def _show_view_summary(self, spec: rviews.ViewSpec) -> None:
        """State what the table says in one line, and how to read it."""
        summary = rviews.summarize(self._last_result, spec)
        text = summary.value_text
        if summary.notes:
            text = f"{text} — " + " ".join(summary.notes)
        self.view_note.setText(text)
        self.view_note.setVisible(True)

    def _render_range(self, matrix: Any, spec: rviews.ViewSpec) -> None:
        self.result_stack.setCurrentWidget(self.range_grid)
        self.range_grid.set_matrix(matrix)
        self.sample_label.setText(f"{matrix.total_opportunities} decisions")
        self.elapsed_label.setText("")
        self.result_note.setText(
            self._note_when_empty(
                matrix.total_opportunities,
                _("Double-click a cell to load the hands behind it."),
            ),
        )
        self.view_note.setText(
            _("{question} — {how}").format(question=spec.question, how=spec.how_to_read),
        )
        self.view_note.setVisible(True)

    def _render_composition(self, composition: Any) -> None:
        self.result_stack.setCurrentWidget(self.composition_view)
        self.composition_view.set_composition(composition)
        self.sample_label.setText(f"{composition.total} decisions")
        self.elapsed_label.setText("")
        self.result_note.setText(self._note_when_empty(composition.total))
        self.view_note.setVisible(False)

    def _render_money(self, report: Any) -> None:
        self.result_stack.setCurrentWidget(self.money_view)
        self.money_view.set_report(report)
        self.sample_label.setText(f"{report.total.hands} hands")
        self.elapsed_label.setText("")
        self.result_note.setText(self._note_when_empty(report.total.hands))
        self.view_note.setVisible(False)

    def _render_sizing_reference(self, reading: Any) -> None:
        """The measured fold rate beside the arithmetic a pure bluff needs (#1060).

        The two columns are different kinds of statement -- one is what the
        population did, the other is a division over the size -- so the note
        under the table says which is which and what the second is not. Neither
        is advice, and the reference column never becomes a target column.
        """
        self.result_stack.setCurrentIndex(0)
        self._last_result = None
        self._has_run = True
        self.empty_state.setVisible(False)
        self.elapsed_label.setText("")
        headers = [
            _("Size faced"),
            _("Decisions"),
            _("Folds"),
            _("Observed fold %"),
            _("Breakeven fold %"),
        ]
        self.result_table.setRowCount(len(reading.rows))
        self.result_table.setColumnCount(len(headers))
        self.result_table.setHorizontalHeaderLabels(headers)
        self.sample_label.setText(_("{count} sizes faced").format(count=len(reading.rows)))
        for index, row in enumerate(reading.rows):
            rate = row.fold_rate
            breakeven = row.breakeven
            span = ""
            if breakeven is not None:
                span = f"{breakeven.low.breakeven_fraction * 100:.1f}"
                if breakeven.high is not None:
                    span += f"-{breakeven.high.breakeven_fraction * 100:.1f}"
            cells = [
                row.bucket,
                str(row.decisions),
                str(row.folds),
                _("no decisions") if rate is None else f"{rate * 100:.1f}%",
                span,
            ]
            for column, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if column:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.result_table.setItem(index, column, item)
        self.result_table.resizeColumnsToContents()
        self.result_note.setText(reading.note)

    def _render_result(self, result: Any) -> None:
        self.result_stack.setCurrentIndex(0)
        self._last_result = result
        self._has_run = True
        self.empty_state.setVisible(False)
        self.sample_label.setText(result.sample_text)
        self.elapsed_label.setText(f"{result.elapsed_ms:.0f} ms")
        columns = result.columns
        if result.empty_reason is not None:
            self.result_table.setRowCount(0)
            self.result_table.setColumnCount(len(columns))
            self._set_result_headers(columns)
            self.result_note.setText(self._note_when_empty(0, result.empty_reason))
            return
        rows = result.rows
        self.result_table.setRowCount(len(rows))
        self.result_table.setColumnCount(len(columns))
        self._set_result_headers(columns)
        install_card_image_delegates(self.result_table, columns)
        for r, row in enumerate(rows):
            group = {col.key: row.get(col.key) for col in columns if col.source == "dimension"}
            for c, col in enumerate(columns):
                value = row.get(col.key)
                text = self._result_cell_text(value, col, row)
                item = QTableWidgetItem(text)
                if col.source == "dimension":
                    item.setData(Qt.ItemDataRole.UserRole, group)
                else:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    style_signed_measure(item, col.key, value, unit=row.get("unit"), metric=result.query.metric)
                self.result_table.setItem(r, c, item)
        self.result_table.resizeColumnsToContents()
        self.result_note.setText(
            _("Double-click a row to load its hands. Numerator/denominator are shown per row.")
            if result.query.group_by
            else _("Double-click the row to load its hands.")
        )
        # Remember the query behind the single ungrouped row.
        self._current_query = result.query
        self._current_group = {}
        if rows:
            self._load_drill(group={})

    @staticmethod
    def _result_cell_text(value: Any, column: Any, row: dict[str, Any]) -> str:
        if value is None:
            return ""
        if column.source == "dimension":
            # Keep the stored filter value in UserRole; render the poker label.
            return rb.value_label(column.key, value)
        if column.key == "frequency_bp" or (column.source == "value" and row.get("unit") == "bp"):
            return f"{value / 100:.1f}%"
        if column.source == "value":
            unit = row.get("unit")
            if unit == "centi":
                return f"{value / 100:.2f}"
            if unit == "cents":
                formatted = f"{float(value):,.2f}".rstrip("0").rstrip(".")
                return f"{formatted} ¢"
        return str(value)

    def _set_result_headers(self, columns) -> None:
        """Write the result headings, and explain the honest ones.

        The engine's words stay -- ``decisions`` and ``numerator`` are the pair
        the analytics epic refuses to hide -- but poker labels say what they
        mean in the tooltip rather than leaving a user to guess.
        """
        explanations = {
            "denominator": _("Every decision the question applies to: the sample size."),
            "numerator": _("How many of those decisions the metric counted."),
            "value": _("The measurement itself, over the sample above."),
        }
        self.result_table.setHorizontalHeaderLabels([_result_header_label(col) for col in columns])
        for index, col in enumerate(columns):
            item = self.result_table.horizontalHeaderItem(index)
            if item is None:
                continue
            if col.source in explanations:
                item.setToolTip(explanations[col.source])
            elif col.source == "dimension":
                item.setToolTip(rlabels.dimension_label(col.key))

    def _on_result_clicked(self, item: QTableWidgetItem) -> None:
        """Double-click a result row: load the hands behind it."""
        row = item.row()
        if isinstance(self._last_result, ExplanationHandle):
            if self._last_result._closed:
                self.result_note.setText(_("This study is stale. Run the query again."))
                return
            if self._explanation_dialog is not None:
                self._explanation_dialog.close()
            self._explanation_dialog = ResearchExplanationDialog(self, self._last_result)
            dialog = self._explanation_dialog
            dialog.destroyed.connect(
                lambda: setattr(self, "_explanation_dialog", None) if self._explanation_dialog is dialog else None
            )
            self._explanation_dialog.show()
            return
        if isinstance(self._last_result, RazzResearchReport):
            self._open_razz_detail(item)
            return
        if isinstance(self._last_result, DrawAdvantageResearchReport):
            rate_item = self.result_table.item(row, 0)
            rate = rate_item.data(_DRAW_RATE_ROLE) if rate_item is not None else None
            if rate is not None:
                self._open_draw_decision_detail(rate)
            return
        group_item = self.result_table.item(row, 0)
        group: dict[str, Any] = group_item.data(Qt.ItemDataRole.UserRole) if group_item else {}
        self._current_group = dict(group or {})
        if isinstance(self._last_result, rb.Comparison):
            self._load_comparison_drill(self.result_table.item(row, 0))
            return
        self.hands_stack.setCurrentIndex(0)
        self.pane_switcher.set_active(2)
        self._load_drill(group=self._current_group)

    def _load_comparison_drill(self, item: QTableWidgetItem | None) -> None:
        """Open one comparison row's four hand sets, hero and field apart.

        The sizes come off the rendered row rather than from the database: the
        comparison has already counted all four, and asking again would be four
        queries to learn what is on screen.
        """
        if self._current_query is None or item is None:
            return
        comparison_row = item.data(_COMPARISON_ROW_ROLE)
        if not isinstance(comparison_row, rb.ComparisonRow):
            return
        self.pane_switcher.set_active(2)
        label = ", ".join(
            f"{rlabels.dimension_label(name)}={rb.value_label(name, value)}"
            for name, value in sorted(comparison_row.group.items())
        )
        context = rdrill.context_from_comparison(
            self._current_query,
            comparison_row.group,
            label=label or rlabels.dimension_label(self._current_query.metric),
        )
        self.hands_stack.setCurrentWidget(self.source_hands)
        self.source_hands.set_context(
            context,
            rdrill.counts_from_comparison_row(comparison_row),
        )

    def _show_row_group(self, row: int, _column: int) -> None:
        """Single click: say which slice the row stands for, before the drill."""
        if isinstance(self._last_result, RazzResearchReport):
            return
        if isinstance(self._last_result, DrawAdvantageResearchReport):
            rate_item = self.result_table.item(row, 0)
            rate = rate_item.data(_DRAW_RATE_ROLE) if rate_item is not None else None
            if rate is not None:
                self.result_note.setText(
                    _("{variant} · rules {rule} · round {round} · {metric}").format(
                        variant=rate.variant,
                        rule=getattr(rate, "rule_version", "unknown"),
                        round=getattr(rate, "draw_number", "—"),
                        metric=rate.metric.replace("_", " "),
                    )
                )
            return
        group_item = self.result_table.item(row, 0)
        group: dict[str, Any] = group_item.data(Qt.ItemDataRole.UserRole) if group_item else {}
        if group:
            rendered = ", ".join(
                f"{rlabels.dimension_label(key)}={rb.value_label(key, value)}"
                for key, value in sorted(group.items())
            )
            self.result_note.setText(rendered)

    # -- drill-down ----------------------------------------------------------

    def _load_drill(self, group: dict[str, Any]) -> None:
        if self._current_query is None:
            return
        self.hands_stack.setCurrentIndex(0)
        numerator = self.drill_mode_combo.currentIndex() == 1
        self._drill_serial += 1
        if self._drill_worker is not None:
            self._retire_worker(self._drill_worker)
            self._drill_worker = None
        self.drill_note.setText(_("Loading hands…"))
        worker = _DrillWorker(self.db, self._current_query, dict(group), numerator, self._drill_serial, self)
        worker.finished_ok.connect(self._on_drill_done)
        worker.failed.connect(self._on_drill_failed)
        # Retire the worker off ``finished``, the way the query path does. That
        # signal is emitted only once ``run`` has returned, so the delete can
        # never land while the thread is still inside its own ``finished_ok``
        # emission -- which is exactly where this worker spends its last
        # moments, and where deleting it aborts the process.
        worker.finished.connect(worker.deleteLater)
        self._drill_worker = worker
        worker.start()

    def _on_drill_done(self, drill: Any, serial: int) -> None:
        if serial != self._drill_serial:
            return
        # Retire the finished worker the way the query path does. Leaving it
        # set kept a dead QThread referenced by the widget for the tab's whole
        # life, and made the attribute useless as "a drill is running" --
        # anything waiting on it waited for ever, a failed drill included.
        # Only the reference goes: the thread deletes itself off ``finished``.
        if self._drill_worker is not None and self._drill_worker.serial == serial:
            self._drill_worker = None
        columns = rb.DRILL_COLUMNS
        self.drill_table.setRowCount(len(drill.rows))
        self.drill_table.setColumnCount(len(columns))
        self.drill_table.setHorizontalHeaderLabels([
            f"{col.heading} (¢)" if col.unit == "cents" else col.heading for col in columns
        ])
        install_card_image_delegates(self.drill_table, columns)
        for r, row in enumerate(drill.rows):
            for c, col in enumerate(columns):
                value = row.get(col.key)
                text = "" if value is None else f"{value} ¢" if col.unit == "cents" else str(value)
                item = QTableWidgetItem(text)
                if col.key in {"heroCards", "board"} and value:
                    item.setToolTip(str(value))
                    item.setData(Qt.ItemDataRole.AccessibleTextRole, str(value))
                if isinstance(value, (int, float)):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    style_signed_measure(item, col.key, value, unit=col.unit)
                self.drill_table.setItem(r, c, item)
        self.drill_table.resizeColumnsToContents()
        note = f"{drill.total_matches} hands"
        if drill.truncated:
            note += f" (showing the last {drill.limit})"
        self.drill_note.setText(note)

    def _on_drill_failed(self, message: str, serial: int) -> None:
        if serial != self._drill_serial:
            return
        if self._drill_worker is not None and self._drill_worker.serial == serial:
            self._drill_worker = None
        self.drill_note.setText(message)

    def _open_hand(self, item: QTableWidgetItem) -> None:
        row = item.row()
        id_item = self.drill_table.item(row, 0)
        if id_item is None or not id_item.text().strip():
            return
        try:
            hand_id = int(id_item.text())
        except ValueError:
            return
        self._open_in_replayer([hand_id])

    def _open_in_replayer(self, hand_ids: list[int], *, decision: DrawDecisionReference | None = None,
                          research_decision: DecisionReference | None = None,
                          shared_decision: tuple[str, int, str | None] | None = None,
                          on_replay_closed: Callable[[], None] | None = None) -> bool:
        replayer = None
        try:
            from fpdb_3_legacy import GuiReplayer

            replayer = GuiReplayer.GuiReplayer(
                self.conf, self.sql, self.main_window, hand_ids, db=self.db,
                show_window=decision is None and research_decision is None and shared_decision is None,
            )
            replayer.play_hand(0)
            available = decision is None or (
                len(hand_ids) == 1 and hand_ids[0] == decision.database_hand_id
                and replayer.seek_draw_decision(decision)
            )
            if available and research_decision is not None:
                replayer.showCards.setChecked(True)
                available = (hand_ids == [research_decision.database_hand_id]
                             and verify_reference(replayer.shared_hand, research_decision)
                             and replayer.seek_before_action(research_decision.action_no, research_decision.player))
            if available and shared_decision is not None:
                from .draw_decision_reference import persisted_identities
                from .Hand import Hand

                actor, action, kind = shared_decision
                row = persisted_identities(replayer.shared_hand).get(action)
                available = bool(row and row[2] == 0 and row[3] == actor and kind in Hand.ACTION
                                 and row[5] == Hand.ACTION[kind]
                                 and replayer.seek_before_action(action, actor))
            if not available:
                replayer.close()
                replayer.deleteLater()
                return False
            if decision is not None or research_decision is not None or shared_decision is not None:
                replayer.show()
            replayer.raise_()
            replayer.activateWindow()
            if not hasattr(self, "replayers"):
                self.replayers: list[Any] = []
            self.replayers.append(replayer)
            replayer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            if on_replay_closed is not None:
                replayer.destroyed.connect(lambda _object=None: on_replay_closed())
            replayer.destroyed.connect(
                lambda _object=None, opened=replayer: self.replayers.remove(opened)
                if opened in self.replayers else None
            )
            return available
        except Exception as exc:  # noqa: BLE001 - replayer failures must not break the browser.
            if replayer is not None:
                replayer.close()
                replayer.deleteLater()
            log.exception("Unable to open hand replayer from research browser")
            QMessageBox.critical(self, _("FPDB Replayer"), f"Unable to open hand replayer:\n{exc}")

    # -- the empty state -----------------------------------------------------
            return False

    def _refresh_empty_state(self) -> None:
        """Fill the first-open screen: example questions and the rebuild note."""
        while self.example_layout.count():
            item = self.example_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        palette = get_theme_palette()
        for question in rb.example_questions():
            link = QLabel(f"• {question.name}")
            set_theme_ink(self._ink_sites, link, "text", palette=palette)
            link.setCursor(Qt.CursorShape.PointingHandCursor)
            link.setToolTip(question.description)
            link.mousePressEvent = lambda _event, preset=question.preset: self._load_example(preset)  # type: ignore[assignment,misc]
            self.example_layout.addWidget(link)
        self.stale_note.setText(self._stale_message())
        self.stale_note.setVisible(bool(self.stale_note.text()))

    def _stale_message(self) -> str:
        """Whether the analytics tables need a rebuild, stated plainly.

        A database imported before the analytics layers existed has no rows to
        answer these questions with; saying so is the difference between an
        empty result and an unexplained one.
        """
        try:
            from fpdb_3_legacy.analytics_lifecycle import stale_subsystems

            stale = stale_subsystems(self.db)
        except Exception:  # noqa: BLE001 - a database without the meta table has nothing to say.
            return ""
        if not stale:
            return ""
        return _(
            "These questions need the analytics tables rebuilt before they can answer: {subsystems}. "
            "Rebuild them from the database menu, then run a question.",
        ).format(subsystems=", ".join(stale))

    def _load_example(self, preset: Any) -> None:
        """A first-run question: fill the builder with it and run it."""
        self._fill_builder(dict(preset))
        self.run_query()

    # -- presets -------------------------------------------------------------

    def _refresh_presets(self) -> None:
        """Rebuild the picker: the shipped library first, then the user's own.

        Built-in presets are read-only data from the package directory and user
        presets from the config directory, so a save can shadow a built-in but
        can never overwrite the shipped definition (#330).
        """
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        builtins = self._builtin_presets()
        if builtins:
            self._add_header(_("-- built-in presets --"))
            for category in presets_lib.categories(builtins):
                self._add_header(self._category_label(category))
                for preset in builtins:
                    if preset.category != category:
                        continue
                    self.preset_combo.addItem(
                        f"    {preset.name}",
                        {"kind": "builtin", "id": preset.id, "preset": preset.query},
                    )
                    self._set_item_tooltip(self.preset_combo.count() - 1, self._builtin_tooltip(preset))
        try:
            stored = self.presets.load()
        except ValueError as exc:
            log.warning("Presets not loaded: %s", exc)
            stored = {}
        self._add_header(_("-- saved presets --"))
        for name in sorted(stored):
            self.preset_combo.addItem(name, {"kind": "user", "name": name, "preset": stored[name]})
        self.preset_combo.setCurrentIndex(0)
        self.preset_combo.blockSignals(False)
        self.preset_combo.setEditText("")

    def _builtin_presets(self):
        """The shipped library, or nothing when it is explicitly disabled."""
        if self._builtins is None:
            try:
                self._builtins = presets_lib.builtin_presets()
            except ValueError as exc:
                log.warning("Shipped presets not loaded: %s", exc)
                self._builtins = ()
            # Presets from enabled user stat packs (#403) are offered with the
            # shipped ones: read-only, namespaced, so a save cannot overwrite them.
            from fpdb_3_legacy import stat_packs  # noqa: PLC0415

            try:
                self._builtins = (*self._builtins, *stat_packs.installed_presets())
            except (OSError, stat_packs.PackError) as exc:
                log.warning("Stat pack presets not loaded: %s", exc)
        return self._builtins

    @staticmethod
    def _category_label(category: str) -> str:
        return f"-- {category.title()} --"

    def _builtin_tooltip(self, preset: Any) -> str:
        hint = _("Adjust: {variables}").format(variables=", ".join(preset.variables)) if preset.variables else ""
        minimum = _("Aim for at least {n} decisions.").format(n=preset.min_sample) if preset.min_sample else ""
        return "\n\n".join(part for part in (preset.description, hint, minimum) if part)

    def _add_header(self, text: str) -> None:
        """A non-selectable section header inside the preset picker."""
        self.preset_combo.addItem(text, None)
        model = self.preset_combo.model()
        item = model.item(self.preset_combo.count() - 1) if hasattr(model, "item") else None
        if item is not None:
            item.setEnabled(False)

    def _set_item_tooltip(self, index: int, text: str) -> None:
        model = self.preset_combo.model()
        item = model.item(index) if hasattr(model, "item") else None
        if item is not None:
            item.setToolTip(text)

    def _fill_builder(self, preset: dict[str, Any]) -> None:
        """Put a preset into the controls, without running it."""
        try:
            clean = rb.validate_preset(preset)
        except ValueError as exc:
            QMessageBox.warning(self, _("Research browser"), str(exc))
            return
        self.set_metric(clean["metric"])
        self.group_edit.setText(", ".join(clean["group_by"]))
        for row in list(self._filter_rows):
            self._remove_filter_row(row)
        for name, value in clean["filters"].items():
            try:
                spec = rb.filter_spec(name)
            except ValueError:
                continue
            self._append_filter_row(spec)
            self._filter_rows[-1].set_value(value)
        # Last, and deliberately: a preset's numerator says *which* of the
        # filtered decisions count, no control can hold it, and filling the rows
        # above fires the signal that forgets it. Dropping it turned "VPIP by
        # position" into 100% at every seat, because every preflop decision then
        # counted as a VPIP (#357).
        self._numerator = dict(clean.get("numerator") or {})
        self._preset_cutoff = dict(clean["cutoff"]) if "cutoff" in clean else None
        self._update_summary()

    @staticmethod
    def _set_row_value(row: _FilterRow, value: Any) -> None:
        row.set_value(value)

    def _apply_preset(self) -> None:
        entry = self.preset_combo.currentData()
        if not isinstance(entry, dict) or not entry.get("preset"):
            return
        self._fill_builder(dict(entry["preset"]))
        self._describe_loaded_preset(entry)
        self.run_query()

    def _describe_loaded_preset(self, entry: dict[str, Any]) -> None:
        """Say which question is loaded and what to make your own (#330)."""
        note = ""
        if entry.get("kind") == "builtin":
            preset = presets_lib.find_preset(self._builtin_presets(), entry.get("id", ""))
            if preset is not None:
                parts = [preset.description]
                if preset.variables:
                    parts.append(
                        _("Adjust {variables} for your own game.").format(
                            variables=", ".join(preset.variables),
                        ),
                    )
                if preset.min_sample:
                    parts.append(_("Aim for at least {n} decisions.").format(n=preset.min_sample))
                note = " ".join(part for part in parts if part)
        self.preset_note.setText(note)

    def _save_preset(self) -> None:
        name, ok = QInputDialog.getText(self, _("Save preset"), _("Name:"))
        if not ok or not name.strip():
            return
        name = name.strip()
        # A shipped preset is never overwritten: saving under its name keeps
        # the built-in intact and stores the user's version beside it.
        saved_as = name
        if presets_lib.is_builtin_name(self._builtin_presets(), name):
            saved_as = f"{name} (mine)"
        preset = self.current_preset()
        try:
            self.presets.save(saved_as, preset)
        except ValueError as exc:
            QMessageBox.warning(self, _("Research browser"), str(exc))
            return
        self._refresh_presets()
        index = self.preset_combo.findText(saved_as)
        if index >= 0:
            self.preset_combo.setCurrentIndex(index)
        if saved_as != name:
            self.preset_note.setText(
                _("Saved as \"{saved}\". The built-in preset \"{original}\" is unchanged.").format(
                    saved=saved_as, original=name,
                ),
            )

    def _delete_preset(self) -> None:
        entry = self.preset_combo.currentData()
        if not isinstance(entry, dict) or entry.get("kind") != "user":
            # A built-in is not the user's to delete.
            return
        self.presets.delete(entry["name"])
        self._refresh_presets()

    # -- lifecycle -----------------------------------------------------------

    def shutdown_workers(self) -> None:
        """Stop browser and source-hand queries before tab destruction.

        ``fpdb.close_tab`` removes a page from the tab widget and calls this
        hook directly; removed child widgets do not receive ``closeEvent``.
        """
        # Invalidate callbacks before waiting: a completed worker may already
        # have queued a result for the GUI thread when its tab is closed.
        if self._scatter_dialog is not None:
            self._scatter_dialog.stop()
            self._scatter_dialog = None
        self._query_serial += 1
        self._drill_serial += 1
        if self._shared_history_dialog is not None:
            # done() retires the dialog worker into the browser shutdown list.
            self._shared_history_dialog.done(0)
            self._shared_history_dialog = None
        if self._preflop_export_dialog is not None:
            self._preflop_export_dialog.done(0)
            self._preflop_export_dialog = None
        workers = live_workers(
            [*self._retired_workers, *([self._worker] if self._worker is not None else []),
             *([self._drill_worker] if self._drill_worker is not None else [])],
        )
        for worker in workers:
            if worker.isRunning():
                worker.requestInterruption()
        for worker in workers:
            if worker.isRunning() and not worker.wait(SourceHandsPane.SHUTDOWN_WAIT_MS):
                worker.wait()
        self._retired_workers.clear()
        if self._explanation_handle is not None:
            self._explanation_handle.close()
            self._explanation_handle = None
        if self._draw_handle is not None:
            self._draw_handle.close()
            self._draw_handle = None
        self._worker = None
        self._drill_worker = None
        self.source_hands.stop()

    def close_owned_database(self) -> None:
        """Release the connection created for this tab."""
        if self._owns_db and self.db is not None:
            with contextlib.suppress(Exception):
                self.db.disconnect()
            self._owns_db = False

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming.  # pylint: disable=invalid-name
        """Delegate native closes to the same hooks used by tab removal."""
        self.shutdown_workers()
        self.close_owned_database()
        super().closeEvent(event)
