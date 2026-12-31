"""Post-session chip flows with a table and an interactive chord view."""

from __future__ import annotations

import logging
import math
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from typing import Any, Literal

from PySide6.QtCore import QDate, QPointF, Qt, QThread, Signal
from PySide6.QtGui import QKeySequence, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF, QShortcut
from PySide6.QtWidgets import (
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from .chip_flow_inspector import inspect_hands, load_metadata
from .chip_flow_presentation import FlowSelection, balance_edges, selection_key
from .chip_flow_privacy import ReviewAliases
from .chip_flow_sankey import FlowSankey
from .chip_flow_study import PeriodComparison, StudyCohort, compare_periods, period_balance
from .chip_flow_units import load_blinds, normalized_amount
from .chip_flow_viewer import open_exact_viewer
from .chip_flows import AggregateEdge, FlowFilter, FlowReport, load_flows
from .i18n import gettext as _
from .research_worker_db import worker_database


def _amount(value: int | Fraction) -> str:
    # Both cash and tournament amounts are stored in hundredths.
    number = Decimal(value.numerator) / Decimal(value.denominator) if isinstance(value, Fraction) else Decimal(value)
    return f"{number.scaleb(-2):.2f}"


def _signed(value: int | Fraction) -> str:
    return ("+" if value > 0 else "") + _amount(value)


class _NumericItem(QTableWidgetItem):
    def __init__(self, value: int, label: str) -> None:
        super().__init__(label)
        self.value = value

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if isinstance(other, _NumericItem):
            return self.value < other.value
        return super().__lt__(other)


class FlowChord(QWidget):
    """Draw the same edges as the accessible table."""

    edge_selected = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(260, 240)
        self.edges: tuple[AggregateEdge, ...] = ()
        self.names: dict[int, str] = {}
        self.paths: list[tuple[int, QPainterPath]] = []
        self.selected = -1

    def set_edges(self, edges: tuple[AggregateEdge, ...], names: dict[int, str]) -> None:
        self.edges, self.names, self.selected = edges, names, -1
        self.paths = []
        self.update()

    def paintEvent(self, _event: Any) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        nodes = sorted({n for item in self.edges for n in (item.edge.source, item.edge.target)},
                       key=lambda n: (n is None, n or 0))
        self.paths = []
        if not nodes or len(nodes) > 10:
            painter.setPen(self.palette().text().color())
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             _("Use the table to inspect these flows.") if nodes else _("No resolved flows"))
            return
        center = QPointF(self.width() / 2, self.height() / 2)
        radius = max(45, min(self.width(), self.height()) / 2 - 54)
        points = {
            n: center + QPointF(math.cos(2 * math.pi * i / len(nodes) - math.pi / 2) * radius,
                                math.sin(2 * math.pi * i / len(nodes) - math.pi / 2) * radius)
            for i, n in enumerate(nodes)
        }
        largest = max(item.edge.amount for item in self.edges) or 1
        for i, item in enumerate(self.edges):
            start, end = points[item.edge.source], points[item.edge.target]
            path = QPainterPath(start)
            delta = end - start
            length = max(1.0, math.hypot(delta.x(), delta.y()))
            control = center + QPointF(-delta.y() / length * 18, delta.x() / length * 18)
            path.quadTo(control, end)
            self.paths.append((i, path))
            color = self.palette().highlight().color()
            color.setAlpha(255 if i == self.selected else 155)
            painter.setPen(QPen(color, float(2 + 5 * item.edge.amount / largest)))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            tip = path.pointAtPercent(0.82)
            previous = path.pointAtPercent(0.78)
            angle = math.atan2(tip.y() - previous.y(), tip.x() - previous.x())
            arrow = QPolygonF([tip, tip - QPointF(math.cos(angle - 0.5) * 9, math.sin(angle - 0.5) * 9),
                               tip - QPointF(math.cos(angle + 0.5) * 9, math.sin(angle + 0.5) * 9)])
            painter.setBrush(color)
            painter.drawPolygon(arrow)
        for node, point in points.items():
            painter.setPen(self.palette().text().color())
            painter.setBrush(self.palette().base())
            painter.drawEllipse(point, 6, 6)
            label = _("Pot") if node is None else self.names.get(node, str(node))
            label = self.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, 90)
            painter.drawText(int(point.x() - 48), int(point.y() + 8), 96, 20, Qt.AlignmentFlag.AlignCenter, label)

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        for i, path in sorted(self.paths, key=lambda pair: pair[0] != self.selected):
            stroker = QPainterPathStroker()
            stroker.setWidth(12)
            if stroker.createStroke(path).contains(event.position()):
                self.selected = i
                self.edge_selected.emit(i)
                self.update()
                return


class _FlowWorker(QThread):
    ready = Signal(object, object, object)
    failed = Signal(str)

    def __init__(self, db: Any, filters: FlowFilter, parent: QWidget, config=None, study=None) -> None:
        super().__init__(parent)
        self.db, self.filters = db, filters
        self.config = config
        self.study = study

    def run(self) -> None:
        try:
            with worker_database(self.db) as db:
                report, names = load_flows(db, self.filters)
                metadata: tuple[Any, ...] = ({}, {})
                if self.config is not None:
                    ids = sorted({hand for group in report.groups for edge in group.edges for hand in edge.hand_ids})
                    try:
                        metadata = load_metadata(db, ids, self.config)
                    except Exception:  # noqa: BLE001 - optional metadata must not hide amounts.
                        logging.getLogger(__name__).debug("Hand metadata unavailable")
                    try:
                        blinds = load_blinds(db, ids)
                    except Exception:  # noqa: BLE001 - unknown blinds remain unavailable.
                        logging.getLogger(__name__).debug("Blind metadata unavailable")
                        blinds = {}
                    metadata = (*metadata, blinds)
                if self.study:
                    first, second = self.study
                    period_balance(first, report)
                    comparison: PeriodComparison | Literal[False] | None = None
                    if second is not None:
                        try:
                            other, _ = load_flows(db, second.query())
                            comparison = compare_periods(first, report, second, other)
                        except Exception:  # noqa: BLE001 - keep the first period available.
                            logging.getLogger(__name__).exception("Second study period unavailable")
                            comparison = False
                    metadata = (*((metadata + ({},))[:3]), comparison)
            self.ready.emit(report, names, metadata)
        except Exception as exc:  # noqa: BLE001 - report the worker failure to the UI.
            self.failed.emit(str(exc))


class GuiChipFlows(QWidget):
    def __init__(self, config: Any, sql: Any, mainwin: Any, *, db: Any = None) -> None:  # noqa: PLR0915
        super().__init__()
        from .Database import Database  # noqa: PLC0415

        self.config, self.sql, self.mainwin = config, sql, mainwin
        self.db = db if db is not None else Database(config, sql=sql)
        self.owns_db = db is None
        self.worker: _FlowWorker | None = None
        self._workers: set[_FlowWorker] = set()
        self._generation = 0
        self._pending: tuple[FlowFilter, int] | None = None
        self._applying_period = False
        self.report: FlowReport | None = None
        self.names: dict[int, str] = {}
        self.edges: tuple[AggregateEdge, ...] = ()
        self.selection: FlowSelection | None = None
        self.dates: dict[int, str] = {}
        self.cards: dict[int, str] = {}
        self.blinds: dict[int, int] = {}
        self.aliases = ReviewAliases()
        self._study: tuple[StudyCohort, StudyCohort | None] | None = None
        self._comparison: PeriodComparison | Literal[False] | None = None
        self._return_to_study = None
        self._comparison_dialog: QWidget | None = None
        self._replayers: list[Any] = []
        self._closing_database = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        content = QWidget()
        root = QVBoxLayout(content)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
        root.addWidget(QLabel(_("Post-session chip flows")))
        self.privacy = QCheckBox(_("Privacy mode"))
        root.addWidget(self.privacy)
        self.privacy_notice = QLabel(_("Amounts may still identify a session."))
        root.addWidget(self.privacy_notice)
        self.privacy_notice.hide()
        self.form = QGridLayout()
        form = self.form
        self.controls: list[QWidget] = []
        self.start, self.end = QLineEdit(), QLineEdit()
        for field, label in ((self.start, _("From")), (self.end, _("Through"))):
            field.setPlaceholderText("YYYY-MM-DD")
            field.setAccessibleName(label)
            control = QWidget()
            layout = QHBoxLayout(control)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(QLabel(label))
            layout.addWidget(field)
            calendar_button = QToolButton()
            calendar_button.setText("▦")
            calendar_button.setAccessibleName(_("{date} calendar").format(date=label))
            menu = QMenu(calendar_button)
            action = QWidgetAction(menu)
            calendar = QCalendarWidget(menu)
            action.setDefaultWidget(calendar)
            menu.addAction(action)
            def pick(day, target=field, popup=menu):
                self._pick_date(day, target, popup)

            calendar.clicked.connect(pick)
            calendar.activated.connect(pick)
            calendar_button.setMenu(menu)
            calendar_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            layout.addWidget(calendar_button)
            self.controls.append(control)
        self.period = QComboBox()
        for label, value in ((_("Custom dates"), "custom"), (_("All dates"), "all"),
                             (_("Today"), "today"), (_("Yesterday"), "yesterday"),
                             (_("Last 7 days"), "week"), (_("Last 30 days"), "month")):
            self.period.addItem(label, value)
        self.period.setAccessibleName(_("Sample period"))
        self.period.currentIndexChanged.connect(lambda: self.apply_period(self.period.currentData()))
        self.controls.insert(0, self.period)
        self.kind = QComboBox()
        for label, value in ((_("All games"), "all"), (_("Cash"), "cash"), (_("Tournaments"), "tournament")):
            self.kind.addItem(label, value)
        self.kind.setAccessibleName(_("Game type"))
        self.controls.append(self.kind)
        self.limit = QSpinBox()
        self.limit.setRange(1, 10000)
        self.limit.setValue(1000)
        self.limit.setAccessibleName(_("Hand limit"))
        self.controls.append(self.limit)
        root.addLayout(form)
        self._build_study_filters(root)
        self.run_button = QPushButton(_("Load flows"))
        self.run_button.clicked.connect(self.load)
        self.controls.append(self.run_button)
        self._layout_controls(False)
        self.status = QLabel(_("Choose a sample and load flows."))
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.replay_status = QLabel()
        self.replay_status.setWordWrap(True)
        root.addWidget(self.replay_status)
        self.group_status = QLabel()
        self.group_status.setWordWrap(True)
        root.addWidget(self.group_status)
        row = QHBoxLayout()
        self.unit = QComboBox()
        self.unit.setAccessibleName(_("Currency or tournament"))
        self.unit.currentIndexChanged.connect(self.render)
        row.addWidget(self.unit)
        self.mode = QComboBox()
        self.mode.addItem(_("Player balance"), "change")
        self.mode.addItem(_("Heads-up duels"), "net")
        self.mode.addItem(_("Pot contributions and collections"), "pot")
        self.mode.currentIndexChanged.connect(self.render)
        row.addWidget(self.mode)
        self.bb = QCheckBox(_("Big blinds"))
        self.bb.toggled.connect(self.render)
        row.addWidget(self.bb)
        root.addLayout(row)
        study_row = QHBoxLayout()
        self.study_status = QLabel()
        self.study_status.setTextFormat(Qt.TextFormat.PlainText)
        self.study_status.setWordWrap(True)
        study_row.addWidget(self.study_status)
        self.compare_button = QPushButton(_("Compare periods"))
        self.compare_button.clicked.connect(self._compare_periods)
        study_row.addWidget(self.compare_button)
        self.return_button = QPushButton(_("Return to Study Explorer"))
        self.return_button.clicked.connect(self._return_to_explorer)
        study_row.addWidget(self.return_button)
        root.addLayout(study_row)
        self.compare_button.hide()
        self.return_button.hide()
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.views = QTabWidget()
        self.sankey = FlowSankey()
        self.sankey.selected.connect(self._select_key)
        self.chord = FlowChord()
        self.chord.edge_selected.connect(self._select_index)
        self.views.addTab(self.sankey, _("Flow"))
        self.views.addTab(self.chord, _("Chord"))
        self.split.addWidget(self.views)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([_("From"), _("To"), _("Amount"), _("Hands")])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.currentCellChanged.connect(lambda row, _col, _oldrow, _oldcol: self.select_edge(row))
        self.table.setSortingEnabled(True)
        self.split.addWidget(self.table)
        self.split.setSizes([500, 500])
        self.tabs = QTabWidget()
        self.tabs.hide()
        self._compact = False
        root.addWidget(self.split, 1)
        root.addWidget(self.tabs, 1)
        self.inspector_status = QLabel()
        self.inspector_status.setTextFormat(Qt.TextFormat.PlainText)
        self.inspector_status.setWordWrap(True)
        root.addWidget(self.inspector_status)
        inspector_controls = QHBoxLayout()
        self.hand_order = QComboBox()
        self.hand_order.addItem(_("Amount"), "amount")
        self.hand_order.addItem(_("Date"), "date")
        self.hand_order.currentIndexChanged.connect(self._refresh_hands)
        inspector_controls.addWidget(self.hand_order)
        self.replay_button = QPushButton(_("Replay"))
        self.replay_button.clicked.connect(self._replay_selected)
        inspector_controls.addWidget(self.replay_button)
        self.viewer_button = QPushButton(_("Hand Viewer"))
        self.viewer_button.clicked.connect(self._open_viewer)
        inspector_controls.addWidget(self.viewer_button)
        root.addLayout(inspector_controls)
        self.hands = QListWidget()
        self.hands.setMaximumHeight(120)
        self.hands.itemDoubleClicked.connect(lambda _item: self._replay_selected())
        self.hands.currentItemChanged.connect(self._show_sources)
        root.addWidget(self.hands)
        self.sources = QTreeWidget()
        self.sources.setHeaderLabels([_("Source"), _("Amount")])
        self.sources.setMaximumHeight(90)
        root.addWidget(self.sources)
        self._selected_item: AggregateEdge | None = None
        self._refresh_hands()
        for field in (self.start, self.end):
            field.textChanged.connect(self._date_changed)
        for signal in (self.kind.currentIndexChanged, self.limit.valueChanged):
            signal.connect(self._filters_changed)
        self._privacy_shortcuts = []
        for key in (QKeySequence.StandardKey.Copy, QKeySequence.StandardKey.Cut, QKeySequence.StandardKey.Save):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.setEnabled(False)
            self._privacy_shortcuts.append(shortcut)
        self.privacy.toggled.connect(self._privacy_changed)

    def _privacy_changed(self, enabled: bool) -> None:
        current = self.hands.currentItem()
        hand_id = current.data(Qt.ItemDataRole.UserRole) if current else None
        if enabled:
            for replayer in tuple(self._replayers):
                replayer.hide()
                replayer.close()
            self._close_comparison()
        self.privacy_notice.setVisible(enabled)
        for control in self.controls:
            if control is not self.run_button:
                control.setVisible(not enabled)
        self.extra_toggle.setVisible(not enabled)
        self.extra_panel.setVisible(not enabled and self.extra_toggle.isChecked())
        self.study_status.setVisible(not enabled)
        self.return_button.setVisible(not enabled and callable(self._return_to_study))
        self.compare_button.setVisible(not enabled and bool(self._comparison))
        self.hand_order.setVisible(not enabled)
        self.sources.setVisible(not enabled)
        for shortcut in self._privacy_shortcuts:
            shortcut.setEnabled(enabled)
        for widget in (self.table, self.hands, self.sources, self.views):
            widget.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu if enabled else Qt.ContextMenuPolicy.DefaultContextMenu)
        self.replay_status.clear()
        if self.report is not None:
            self._populate_units(self.report, self.unit.currentData())
            self._set_reference_players()
            self._set_summary(self.report)
            self.render()
            self._restore_hand_selection(hand_id)
        elif enabled:
            self.unit.clear()
            self.status.setText(_("Choose a sample and load flows."))

    def _restore_hand_selection(self, hand_id) -> None:
        if hand_id is None:
            return
        for row in range(self.hands.count()):
            if self.hands.item(row).data(Qt.ItemDataRole.UserRole) == hand_id:
                self.hands.setCurrentRow(row)
                break

    def _display_names(self) -> dict[int, str]:
        if self.privacy.isChecked():
            return {player: self.aliases.player(player) for player in self.aliases.players}
        return self.names

    def _unit_label(self, unit) -> str:
        if unit.kind == "cash":
            return unit.currency
        if self.privacy.isChecked():
            return self.aliases.event(unit.event_id)
        event = str(unit.event_id)
        return _("{tournament} {id} · {chips}").format(tournament=_("Tournament"), id=event, chips=_("chips"))

    def _populate_units(self, report, selected=None) -> None:
        self.unit.blockSignals(True)
        self.unit.clear()
        for group in report.groups:
            self.unit.addItem(self._unit_label(group.unit), group.unit)
        if selected is not None:
            index = self.unit.findData(selected)
            if index >= 0:
                self.unit.setCurrentIndex(index)
        self.unit.blockSignals(False)

    def _pick_date(self, day: QDate, field: QLineEdit, menu: QMenu) -> None:
        field.setText(day.toString("yyyy-MM-dd"))
        menu.close()

    def _layout_controls(self, compact: bool) -> None:
        for control in self.controls:
            self.form.removeWidget(control)
        columns = 2 if compact else 3
        for index, control in enumerate(self.controls):
            self.form.addWidget(control, index // columns, index % columns)

    def _build_study_filters(self, root: QVBoxLayout) -> None:
        from .Card import games  # noqa: PLC0415

        self.extra_toggle = QToolButton()
        self.extra_toggle.setText(_("Poker filters"))
        self.extra_toggle.setCheckable(True)
        root.addWidget(self.extra_toggle)
        self.extra_panel = QWidget()
        form = QFormLayout(self.extra_panel)
        self.variant, self.limit_type, self.reference, self.position = (QComboBox() for _ in range(4))
        for combo in (self.variant, self.limit_type, self.reference, self.position):
            combo.addItem(_("Any"), None)
        for game in sorted(games):
            self.variant.addItem(game, game)
        for code in ("nl", "pl", "fl", "cn", "cp", "cf"):
            self.limit_type.addItem(code.upper(), code)
        for code in ("B", "S", "0", "1", "2", "3", "4", "5", "6", "7", "8", "9"):
            self.position.addItem(code, code)
        self.stake = QDoubleSpinBox()
        self.stake.setDecimals(2)
        self.stake.setRange(0, 100000000)
        self.stake.setSpecialValueText(_("Any"))
        for label, control in ((_("Variant"), self.variant), (_("Limit type"), self.limit_type),
                               (_("Big blind stake"), self.stake), (_("Reference player"), self.reference),
                               (_("Position"), self.position)):
            form.addRow(label, control)
        root.addWidget(self.extra_panel)
        self.extra_panel.hide()
        self.extra_toggle.toggled.connect(self.extra_panel.setVisible)
        for signal in (self.variant.currentIndexChanged, self.limit_type.currentIndexChanged,
                       self.reference.currentIndexChanged, self.position.currentIndexChanged, self.stake.valueChanged):
            signal.connect(self._filters_changed)

    def apply_period(self, period: str) -> None:
        if period == "custom":
            return
        today = QDate.currentDate()
        bounds = {"all": ("", ""), "today": (today, today), "yesterday": (today.addDays(-1), today.addDays(-1)),
                  "week": (today.addDays(-6), today), "month": (today.addDays(-29), today)}
        if period not in bounds:
            return
        start, end = bounds[period]
        self._applying_period = True
        try:
            self.start.setText(start.toString("yyyy-MM-dd") if isinstance(start, QDate) else start)
            self.end.setText(end.toString("yyyy-MM-dd") if isinstance(end, QDate) else end)
        finally:
            self._applying_period = False

    def _date_changed(self, *_args: Any) -> None:
        if not self._applying_period:
            self.period.setCurrentIndex(0)
        self._filters_changed()

    def _filters_changed(self, *_args: Any) -> None:
        self._generation += 1
        self._comparison = None
        self._close_comparison()
        self.compare_button.hide()
        self._pending = None
        if self.report is None and not self._workers:
            return
        self.report = None
        self.edges = ()
        self.selection = None
        self._selected_item = None
        self._refresh_hands()
        self.table.setRowCount(0)
        self.hands.clear()
        self.chord.set_edges((), {})
        self.sankey.set_flows(None, "", (), {})
        self.unit.clear()
        self.group_status.clear()
        self.replay_status.clear()
        self.run_button.setEnabled(True)
        self.status.setText(_("Filters changed. Analyze the selection to update the report."))

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not hasattr(self, "tabs"):
            return
        compact = self.width() < 800
        if compact == self._compact:
            return
        self._compact = compact
        self._layout_controls(compact)
        if compact:
            self.tabs.addTab(self.views, _("Diagram"))
            self.tabs.addTab(self.table, _("Table"))
            self.split.hide()
            self.tabs.show()
        else:
            while self.tabs.count():
                self.tabs.removeTab(0)
            self.split.addWidget(self.views)
            self.split.addWidget(self.table)
            self.tabs.hide()
            self.split.show()
            self.views.show()
            self.table.show()

    def load(self) -> None:
        try:
            filters = FlowFilter(self.start.text().strip(), self.end.text().strip(),
                                 self.kind.currentData(), self.limit.value(), local_dates=True,
                                 variant=self.variant.currentData(), limit_type=self.limit_type.currentData(),
                                 big_blind=round(self.stake.value() * 100) or None,
                                 player_id=self.reference.currentData(), position=self.position.currentData())
        except ValueError as exc:
            self.status.setText(_("Invalid sample filter.") if self.privacy.isChecked() else str(exc))
            return
        self._study = None
        self._comparison = None
        self._close_comparison()
        self._return_to_study = None
        self.return_button.hide()
        self.study_status.clear()
        self.compare_button.hide()
        self._start_query(filters)

    def load_study(self, first, second=None, *, return_to_study=None) -> None:
        """Entry point for an Explorer caller with already resolved cohorts."""
        translated_chips = _('chips')
        if second and (first.unit != second.unit or first.player_id != second.player_id):
            raise ValueError(_("Study periods require the same unit and player identity."))
        self._generation += 1
        self.run_button.setEnabled(True)
        self._study = (first, second)
        self._comparison = None
        self._close_comparison()
        self._return_to_study = return_to_study
        self.return_button.setVisible(not self.privacy.isChecked() and callable(return_to_study))
        self.compare_button.hide()
        unit = first.unit.currency if first.unit.kind == "cash" else f"{first.unit.event_id} · {translated_chips}"
        self.study_status.setText(_("Study · {player} · {hands} hands · cap {cap} · {unit} · {filters}").format(
            player=first.player_id, hands=len(first.hand_ids), cap=first.cap, unit=unit, filters=dict(first.filters)))
        self.study_status.setVisible(not self.privacy.isChecked())
        self._start_query(first.query())

    def _start_query(self, filters: FlowFilter) -> None:
        if self.worker is not None and self.worker.isRunning() and not self.run_button.isEnabled():
            return
        self._generation += 1
        generation = self._generation
        self.report = None
        self.edges = ()
        self.selection = None
        self._selected_item = None
        self._refresh_hands()
        self.table.setRowCount(0)
        self.hands.clear()
        self.group_status.clear()
        self.chord.set_edges((), {})
        self.sankey.set_flows(None, "", (), {})
        self.run_button.setEnabled(False)
        self.replay_status.clear()
        self.status.setText(_("Loading flows…"))
        if self.worker is not None:
            self._pending = filters, generation
            return
        self._start_worker(filters, generation)

    def _start_worker(self, filters: FlowFilter, generation: int) -> None:
        self.worker = _FlowWorker(self.db, filters, self, self.config, self._study)
        worker = self.worker
        self._workers.add(worker)
        worker.ready.connect(lambda report, names, metadata: self.loaded(report, names, metadata)
                             if generation == self._generation else None)
        worker.failed.connect(lambda message: self.failed(message) if generation == self._generation else None)
        worker.finished.connect(lambda: self._worker_finished(worker, generation))
        self.worker.start()

    def _worker_finished(self, worker: _FlowWorker, generation: int) -> None:
        self._workers.discard(worker)
        if worker is self.worker:
            self.worker = None
        worker.deleteLater()
        pending, self._pending = self._pending, None
        if pending is not None and pending[1] == self._generation:
            self._start_worker(*pending)
        elif generation == self._generation:
            self.run_button.setEnabled(True)

    def loaded(self, report: FlowReport, names: dict[int, str], metadata=None) -> None:
        self.report, self.names = report, names
        self.aliases.reset(report, names)
        self.dates, self.cards = (metadata or ({}, {}))[:2]
        self.blinds = metadata[2] if metadata and len(metadata) > 2 else {}
        self._comparison = metadata[3] if metadata and len(metadata) > 3 else None
        if self._study and self._study[1] is not None:
            self.compare_button.setVisible(not self.privacy.isChecked() and bool(self._comparison))
            if self._comparison is False:
                self.study_status.setText(self.study_status.text() + " · " + _("Second period unavailable"))
        self._set_reference_players()
        self._populate_units(report)
        self._set_summary(report)
        self.render()
        if self._study:
            player = self._study[0].player_id
            for item in self.edges:
                if player in (item.edge.source, item.edge.target):
                    self._select_key(selection_key(self.unit.currentData(), self.mode.currentData(), item))
                    break

    def _set_summary(self, report) -> None:
        reasons = (str(sum(count for _, count in report.exclusions)) if self.privacy.isChecked() else
                   ", ".join(f"{reason}: {count}" for reason, count in report.exclusions))
        self.status.setText(
            _("Examined {total} hands · {resolved} reconciled · Excluded {excluded}").format(
                total=report.examined, resolved=sum(g.resolved for g in report.groups),
                excluded=reasons or "0",
            ),
        )
        if not report.examined:
            self.status.setText(_("No hands match the selected sample."))

    def _set_reference_players(self) -> None:
        self.reference.blockSignals(True)
        selected_player = self.reference.currentData()
        self.reference.clear()
        self.reference.addItem(_("Any"), None)
        players = dict(self._display_names())
        if selected_player is not None:
            players.setdefault(selected_player, self.aliases.player(selected_player) if self.privacy.isChecked() else str(selected_player))
        for player, name in sorted(players.items(), key=lambda pair: (pair[1], pair[0])):
            self.reference.addItem(name, player)
        self.reference.setCurrentIndex(max(0, self.reference.findData(selected_player)))
        self.reference.blockSignals(False)

    def _close_comparison(self) -> None:
        """Discard the dialog when the report it describes is no longer current."""
        dialog, self._comparison_dialog = self._comparison_dialog, None
        if dialog is not None:
            dialog.close()

    def _compare_periods(self) -> None:
        if self.privacy.isChecked() or not self._comparison or not self._study:
            return
        if self._comparison_dialog is not None:
            self._comparison_dialog.raise_()
            self._comparison_dialog.activateWindow()
            return
        from .chip_flow_comparison import FlowComparisonDialog  # noqa: PLC0415

        unit = self._study[0].unit
        label = unit.currency if unit.kind == "cash" else str(unit.event_id) + " · " + _("chips")
        dialog = FlowComparisonDialog(self._comparison, self._study, lambda value: f"{_signed(value)} {label}",
                                      self.open_hand, self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        self._comparison_dialog = dialog
        dialog.destroyed.connect(lambda: setattr(self, "_comparison_dialog", None)
                                 if self._comparison_dialog is dialog else None)

    def _return_to_explorer(self) -> None:
        if not self.privacy.isChecked() and callable(self._return_to_study):
            self._return_to_study()

    def failed(self, message: str) -> None:
        self.report = None
        self.group_status.clear()
        self.status.setText(_("Chip flows could not be loaded.") if self.privacy.isChecked() else
                            _("Flows unavailable: {message}").format(message=message))

    def _name(self, player: int | None) -> str:
        if player is None:
            return _("Pot")
        if self.privacy.isChecked():
            return self.aliases.player(player)
        return self.names.get(player, str(player))

    def _edge_value(self, item: AggregateEdge):
        if not self.bb.isChecked():
            return item.edge.amount
        value = normalized_amount(((s.hand_id, s.amount) for s in item.sources), self.blinds)
        return abs(value * 100) if value is not None else None

    def _display_amount(self, value) -> str:
        if value is None:
            return _("Unavailable")
        return _amount(value) + (" BB" if self.bb.isChecked() else "")

    def render(self) -> None:
        if self.report is None:
            return
        group = next((g for g in self.report.groups if g.unit == self.unit.currentData()), None)
        mode = self.mode.currentData()
        if group:
            charge = _amount(group.charges)
            self.group_status.setText(_("{unit} · {resolved} reconciled hands · {heads} heads-up net transfers · "
                                        "Charges {charge}").format(
                unit=self._unit_label(group.unit),
                resolved=group.resolved, heads=group.heads_up, charge=charge))
            if mode == "net" and not group.heads_up:
                self.group_status.setText(self.group_status.text() + " · " + _("No heads-up net transfers"))
            if self.bb.isChecked():
                hands = {h for edge in group.edges for h in edge.hand_ids}
                known = len(hands.intersection(self.blinds))
                self.group_status.setText(self.group_status.text() + " · " +
                                          _("Verified blinds {known}/{total} hands").format(known=known, total=len(hands)))
        kinds = {"net": {"net"}, "pot": {"contribution", "collection"}}
        if group and mode == "change":
            self.edges = balance_edges(group)
        else:
            self.edges = tuple(e for e in group.edges if e.edge.kind in kinds[mode]) if group else ()
        keys = tuple(selection_key(group.unit, mode, e) for e in self.edges) if group else ()
        if self.selection not in keys:
            self.selection = None
        self._populate_table(keys)
        display = tuple(replace(item, edge=replace(item.edge, amount=self._edge_value(item))) for item in self.edges)
        complete = all(item.edge.amount is not None for item in display)
        self.chord.set_edges(display if complete else (), self._display_names())
        self.sankey.set_flows(group.unit if group else None, mode, display if complete else (), self._display_names(), self.selection)
        self.views.setEnabled(complete)
        if not complete and self._compact:
            self.tabs.setCurrentWidget(self.table)
        self.hands.clear()
        if self.edges:
            self._select_key(self.selection or keys[0])
        else:
            self._selected_item = None
            self._refresh_hands()

    def _populate_table(self, keys) -> None:
        self.table.blockSignals(True)
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self.edges))
        for row, item in enumerate(self.edges):
            edge = item.edge
            value = self._edge_value(item)
            amount = self._display_amount(value)
            for col, value in enumerate((self._name(edge.source), self._name(edge.target), amount, str(len(item.hand_ids)))):
                cell = (_NumericItem(self._edge_value(item) if self._edge_value(item) is not None else -1, value) if col == 2 else
                        _NumericItem(len(item.hand_ids), value) if col == 3 else QTableWidgetItem(value))
                cell.setData(Qt.ItemDataRole.UserRole, keys[row])
                self.table.setItem(row, col, cell)
        self.table.setSortingEnabled(True)
        self.table.resizeColumnsToContents()
        self.table.blockSignals(False)

    def select_edge(self, row: int) -> None:
        cell = self.table.item(row, 0) if row >= 0 else None
        if cell is not None:
            self._select_key(cell.data(Qt.ItemDataRole.UserRole))

    def _select_index(self, index: int) -> None:
        if 0 <= index < len(self.edges):
            self._select_key(selection_key(self.unit.currentData(), self.mode.currentData(), self.edges[index]))

    def _select_key(self, key: FlowSelection) -> None:
        if not self.report:
            return
        keys = [selection_key(self.unit.currentData(), self.mode.currentData(), item) for item in self.edges]
        if key not in keys:
            return
        self.selection = key
        index = keys.index(key)
        self.chord.selected = index
        self.chord.update()
        self.sankey.current = key if key in self.sankey.keys else None
        self.sankey.setAccessibleDescription(self.sankey._description(key) if key in self.sankey.keys else "")
        self.sankey.update()
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == key:
                if self.table.currentRow() != row:
                    self.table.blockSignals(True)
                    self.table.selectRow(row)
                    self.table.blockSignals(False)
                break
        self.replay_status.clear()
        self._selected_item = self.edges[index]
        self._refresh_hands()

    def _refresh_hands(self, *_args) -> None:
        current = self.hands.currentItem()
        previous_id = current.data(Qt.ItemDataRole.UserRole) if current else None
        self.hands.clear()
        self.sources.clear()
        self.replay_button.setEnabled(False)
        self.viewer_button.setEnabled(False)
        item = self._selected_item
        if item is None:
            self.inspector_status.clear()
            return
        balance = self.mode.currentData() == "change"
        rows = inspect_hands(item, balance=balance, dates=self.dates, cards=self.cards,
                             order=self.hand_order.currentData())
        if self.bb.isChecked() and self.hand_order.currentData() == "amount":
            def bb_order(row):
                amount = normalized_amount([(row.hand_id, row.amount)], self.blinds)
                return (amount is None, -abs(amount or 0), row.hand_id)
            rows = tuple(sorted(rows, key=bb_order))
        if balance:
            player = item.edge.source if item.edge.source is not None else item.edge.target
            related = [e for e in self.edges if player in (e.edge.source, e.edge.target)]
            gains = self._sum_display(e for e in related if e.edge.target == player)
            losses = self._sum_display(e for e in related if e.edge.source == player)
            self.inspector_status.setText(_("{player} · Net {net} · Gains {gains} · Losses {losses} · {hands} hands").format(
                player=self._name(player), net=(_signed(gains - losses) if gains is not None and losses is not None
                                                else _("Unavailable")),
                gains=self._display_amount(gains), losses=self._display_amount(losses), hands=len(rows)))
        else:
            self.inspector_status.setText(_("{source} → {target} · {amount} · {hands} hands").format(
                source=self._name(item.edge.source), target=self._name(item.edge.target),
                amount=self._display_amount(self._edge_value(item)), hands=len(rows)))
        for row in rows:
            value: int | Fraction | None = row.amount
            if self.bb.isChecked():
                value = normalized_amount([(row.hand_id, row.amount)], self.blinds)
                value = value * 100 if value is not None else None
            amount = (_signed(value) + (" BB" if self.bb.isChecked() else "")) if balance and value is not None else self._display_amount(value)
            details = (self.aliases.hand(row.hand_id), amount) if self.privacy.isChecked() else (
                row.hand_id, amount, row.date, row.cards)
            label = " · ".join(str(value) for value in details if value != "")
            entry = QListWidgetItem(label)
            entry.setData(Qt.ItemDataRole.UserRole, row.hand_id)
            entry.setData(Qt.ItemDataRole.UserRole + 1, row.sources)
            self.hands.addItem(entry)
        self.viewer_button.setEnabled(bool(rows) and not self.privacy.isChecked())
        if rows:
            selected = next((i for i, row in enumerate(rows) if row.hand_id == previous_id), 0)
            self.hands.setCurrentRow(selected)

    def _sum_display(self, items):
        values = [self._edge_value(item) for item in items]
        return None if any(value is None for value in values) else sum(values)

    def _show_sources(self, current, _previous) -> None:
        self.sources.clear()
        self.replay_button.setEnabled(current is not None and not self.privacy.isChecked())
        if current is None or self.privacy.isChecked():
            return
        for source in current.data(Qt.ItemDataRole.UserRole + 1) or ():
            labels = []
            if source.pot_id is not None:
                labels.append(_("Pot {id}").format(id=source.pot_id))
            if source.board_id is not None:
                labels.append(_("Board {id}").format(id=source.board_id))
            if labels:
                value = source.amount
                if self.bb.isChecked():
                    value = normalized_amount([(source.hand_id, value)], self.blinds)
                    value = value * 100 if value is not None else None
                amount = (_signed(value) if value is not None else _("Unavailable"))
                self.sources.addTopLevelItem(QTreeWidgetItem([" · ".join(labels), amount]))

    def _replay_selected(self) -> None:
        if self.privacy.isChecked():
            return
        item = self.hands.currentItem()
        if item is not None:
            self.open_hand(item.data(Qt.ItemDataRole.UserRole))

    def _open_viewer(self) -> None:
        if self.privacy.isChecked():
            return
        self.replay_status.clear()
        ids = [self.hands.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.hands.count())]
        if ids and not open_exact_viewer(self.mainwin, ids):
            self.replay_status.setText(_("The exact selection could not be opened in Hand Viewer."))

    def open_hand(self, hand_id: int) -> None:
        if self.privacy.isChecked():
            return
        from .GuiReplayer import GuiReplayer  # noqa: PLC0415

        try:
            replayer = GuiReplayer(self.config, self.sql, self.mainwin, [hand_id], db=self.db)
            replayer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self._replayers.append(replayer)
            replayer.destroyed.connect(lambda _obj=None, player=replayer: self._forget_replayer(player))
            replayer.play_hand(0)
            replayer.raise_()
            replayer.activateWindow()
        except Exception as exc:  # noqa: BLE001 - keep the report open if replay fails.
            self.replay_status.setText(_("Replay unavailable: {message}").format(message=exc))

    def _forget_replayer(self, replayer) -> None:
        if replayer in self._replayers:
            self._replayers.remove(replayer)
        if self._closing_database and not self._replayers:
            self.close_owned_database()

    def shutdown_workers(self) -> None:
        """Join the query before the owning tab or its database is removed."""
        self._generation += 1
        self._pending = None
        self._close_comparison()
        for worker in tuple(self._workers):
            if worker.isRunning():
                worker.wait()
        if self.worker is not None and self.worker.isRunning():
            self.worker.wait()

    def close_owned_database(self) -> None:
        self._closing_database = True
        for replayer in tuple(self._replayers):
            replayer.hide()
            replayer.close()
        if self._replayers:
            return
        if self.owns_db:
            self.db.disconnect()
            self.owns_db = False

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self.shutdown_workers()
        self.close_owned_database()
        super().closeEvent(event)
