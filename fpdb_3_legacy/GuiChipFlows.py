"""Post-session chip flows with a table and an interactive chord view."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

from PySide6.QtCore import QPointF, Qt, QThread, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .chip_flows import AggregateEdge, FlowFilter, FlowReport, load_flows
from .i18n import gettext as _
from .research_worker_db import worker_database


def _amount(value: int, kind: str) -> str:
    return str(value) if kind == "tournament" else f"{Decimal(value).scaleb(-2):.2f}"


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
        largest = max(item.edge.amount for item in self.edges)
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
            painter.setPen(QPen(color, 2 + 5 * item.edge.amount / largest))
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
    ready = Signal(object, object)
    failed = Signal(str)

    def __init__(self, db: Any, filters: FlowFilter, parent: QWidget) -> None:
        super().__init__(parent)
        self.db, self.filters = db, filters

    def run(self) -> None:
        try:
            with worker_database(self.db) as db:
                report, names = load_flows(db, self.filters)
            self.ready.emit(report, names)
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
        self.report: FlowReport | None = None
        self.names: dict[int, str] = {}
        self.edges: tuple[AggregateEdge, ...] = ()
        self._replayers: list[Any] = []
        root = QVBoxLayout(self)
        root.addWidget(QLabel(_("Post-session chip flows")))
        form = QGridLayout()
        self.start, self.end = QLineEdit(), QLineEdit()
        for field in (self.start, self.end):
            field.setPlaceholderText("YYYY-MM-DD")
        form.addWidget(QLabel(_("From")), 0, 0)
        form.addWidget(self.start, 0, 1)
        form.addWidget(QLabel(_("Through")), 0, 2)
        form.addWidget(self.end, 0, 3)
        self.kind = QComboBox()
        for label, value in ((_("All games"), "all"), (_("Cash"), "cash"), (_("Tournaments"), "tournament")):
            self.kind.addItem(label, value)
        form.addWidget(QLabel(_("Game type")), 1, 0)
        form.addWidget(self.kind, 1, 1)
        self.limit = QSpinBox()
        self.limit.setRange(1, 10000)
        self.limit.setValue(1000)
        form.addWidget(QLabel(_("Hand limit")), 1, 2)
        form.addWidget(self.limit, 1, 3)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        root.addLayout(form)
        self.run_button = QPushButton(_("Load flows"))
        self.run_button.clicked.connect(self.load)
        root.addWidget(self.run_button)
        self.status = QLabel(_("Choose a sample and load flows."))
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        row = QHBoxLayout()
        self.unit = QComboBox()
        self.unit.setAccessibleName(_("Currency or tournament"))
        self.unit.currentIndexChanged.connect(self.render)
        row.addWidget(self.unit)
        self.mode = QComboBox()
        self.mode.addItem(_("Player net changes"), "change")
        self.mode.addItem(_("Heads-up net transfers"), "net")
        self.mode.addItem(_("Pot contributions and collections"), "pot")
        self.mode.currentIndexChanged.connect(self.render)
        row.addWidget(self.mode)
        root.addLayout(row)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.chord = FlowChord()
        self.chord.edge_selected.connect(self.select_edge)
        self.split.addWidget(self.chord)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([_("From"), _("To"), _("Amount"), _("Hands")])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.currentCellChanged.connect(lambda row, _col, _oldrow, _oldcol: self.select_edge(row))
        self.split.addWidget(self.table)
        self.split.setSizes([500, 500])
        self.tabs = QTabWidget()
        self.tabs.hide()
        self._compact = False
        root.addWidget(self.split, 1)
        root.addWidget(self.tabs, 1)
        root.addWidget(QLabel(_("Contributing hands · double-click to replay")))
        self.hands = QListWidget()
        self.hands.setMaximumHeight(120)
        self.hands.itemDoubleClicked.connect(lambda item: self.open_hand(item.data(Qt.ItemDataRole.UserRole)))
        root.addWidget(self.hands)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not hasattr(self, "tabs"):
            return
        compact = self.width() < 800
        if compact == self._compact:
            return
        self._compact = compact
        if compact:
            self.tabs.addTab(self.chord, _("Chord"))
            self.tabs.addTab(self.table, _("Table"))
            self.split.hide()
            self.tabs.show()
        else:
            while self.tabs.count():
                self.tabs.removeTab(0)
            self.split.addWidget(self.chord)
            self.split.addWidget(self.table)
            self.tabs.hide()
            self.split.show()

    def load(self) -> None:
        try:
            filters = FlowFilter(self.start.text().strip(), self.end.text().strip(),
                                 self.kind.currentData(), self.limit.value())
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if self.worker is not None and self.worker.isRunning():
            return
        self.report = None
        self.edges = ()
        self.table.setRowCount(0)
        self.hands.clear()
        self.chord.set_edges((), {})
        self.run_button.setEnabled(False)
        self.status.setText(_("Loading flows…"))
        self.worker = _FlowWorker(self.db, filters, self)
        self.worker.ready.connect(self.loaded)
        self.worker.failed.connect(self.failed)
        self.worker.finished.connect(lambda: self.run_button.setEnabled(True))
        self.worker.start()

    def loaded(self, report: FlowReport, names: dict[int, str]) -> None:
        self.report, self.names = report, names
        self.unit.blockSignals(True)
        self.unit.clear()
        for group in report.groups:
            unit = group.unit
            tournament, chips = _("Tournament"), _("chips")
            label = unit.currency if unit.kind == "cash" else f"{tournament} {unit.event_id} · {chips}"
            self.unit.addItem(label, unit)
        self.unit.blockSignals(False)
        reasons = ", ".join(f"{reason}: {count}" for reason, count in report.exclusions)
        self.status.setText(
            _("Examined {total} hands · {resolved} reconciled · Excluded {excluded}").format(
                total=report.examined, resolved=sum(g.resolved for g in report.groups),
                excluded=reasons or "0",
            ),
        )
        self.render()

    def failed(self, message: str) -> None:
        self.status.setText(_("Flows unavailable: {message}").format(message=message))

    def _name(self, player: int | None) -> str:
        return _("Pot") if player is None else self.names.get(player, str(player))

    def render(self) -> None:
        if self.report is None:
            return
        group = next((g for g in self.report.groups if g.unit == self.unit.currentData()), None)
        mode = self.mode.currentData()
        if group:
            charge = _amount(group.charges, group.unit.kind)
            reasons = ", ".join(f"{reason}: {count}" for reason, count in self.report.exclusions) or "0"
            self.status.setText(_("Examined {total} hands · {resolved} reconciled · {heads} heads-up net transfers · "
                                  "Charges {charge} · Excluded {excluded}").format(
                total=self.report.examined, resolved=group.resolved, heads=group.heads_up,
                charge=charge, excluded=reasons,
            ))
        kinds = {"net": {"net"}, "change": {"change"}, "pot": {"contribution", "collection"}}
        self.edges = tuple(e for e in group.edges if e.edge.kind in kinds[mode]) if group else ()
        unit_kind = group.unit.kind if group else "cash"
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.edges))
        for row, item in enumerate(self.edges):
            edge = item.edge
            amount = _amount(edge.amount, unit_kind)
            for col, value in enumerate((self._name(edge.source), self._name(edge.target), amount, str(len(item.hand_ids)))):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        self.table.blockSignals(False)
        self.chord.set_edges(self.edges, self.names)
        self.hands.clear()
        if self.edges:
            self.table.selectRow(0)
            self.select_edge(0)

    def select_edge(self, row: int) -> None:
        if not 0 <= row < len(self.edges):
            return
        self.chord.selected = row
        self.chord.update()
        if self.table.currentRow() != row:
            self.table.selectRow(row)
        self.hands.clear()
        for source in self.edges[row].sources:
            label = str(source.hand_id)
            pot, board = _("Pot"), _("Board")
            if source.pot_id is not None:
                label += f" · {pot} {source.pot_id}"
            if source.board_id is not None:
                label += f" · {board} {source.board_id}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, source.hand_id)
            self.hands.addItem(item)

    def open_hand(self, hand_id: int) -> None:
        from .GuiReplayer import GuiReplayer  # noqa: PLC0415

        try:
            replayer = GuiReplayer(self.config, self.sql, self.mainwin, [hand_id], db=self.db)
            replayer.play_hand(0)
            replayer.raise_()
            replayer.activateWindow()
            self._replayers.append(replayer)
        except Exception as exc:  # noqa: BLE001 - keep the report open if replay fails.
            self.status.setText(_("Replay unavailable: {message}").format(message=exc))

    def shutdown_workers(self) -> None:
        """Join the query before the owning tab or its database is removed."""
        if self.worker is not None and self.worker.isRunning():
            self.worker.wait()

    def close_owned_database(self) -> None:
        if self.owns_db:
            self.db.disconnect()
            self.owns_db = False

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self.shutdown_workers()
        self.close_owned_database()
        super().closeEvent(event)
