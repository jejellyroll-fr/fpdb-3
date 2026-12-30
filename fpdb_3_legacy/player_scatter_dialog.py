"""Accessible Research scatter plot with a matching, sortable player table."""

from __future__ import annotations

import json
import threading
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QDate,
    QModelIndex,
    QObject,
    QRunnable,
    QSettings,
    Qt,
    QThreadPool,
    Signal,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import player_scatter as scatter
from .i18n import gettext as _
from .research_worker_db import worker_database

_LIVE: set[ScatterWorker] = set()


def axis_label(axis: str) -> str:
    return {"vpip": _("VPIP (%)"), "pfr": _("PFR (%)"), "bb100": _("Big blinds / 100 hands"),
            "hands": _("Hands")}[axis]


class WorkerSignals(QObject):
    done = Signal(int, object, str)


class ScatterWorker(QRunnable):
    def __init__(self, serial: int, db: Any, task: Callable[[Any, Callable[[], bool]], Any]) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.serial = serial
        self.db = db
        self.task = task
        self.cancelled = threading.Event()
        self.finished = threading.Event()
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            with worker_database(self.db) as db:
                if self.cancelled.is_set():
                    raise InterruptedError("Cancelled")
                result = self.task(db, self.cancelled.is_set)
            self.signals.done.emit(self.serial, result, "")
        except Exception as exc:  # noqa: BLE001 - errors must reach the dialog
            self.signals.done.emit(self.serial, None, str(exc))
        finally:
            self.finished.set()
            _LIVE.discard(self)


class PlayerTable(QAbstractTableModel):  # pylint: disable=invalid-name
    def __init__(self) -> None:
        super().__init__()
        self.points: list[scatter.PlayerPoint] = []
        self.names: dict[tuple[int, int], str] = {}
        self.axis_x, self.axis_y = "vpip", "bb100"

    def set_points(self, points: list[scatter.PlayerPoint], x: str, y: str) -> None:
        self.beginResetModel()
        self.points, self.axis_x, self.axis_y = list(points), x, y
        counts = Counter((p.site_id, p.player) for p in points)
        self.names = {p.key: f"{p.player} [{p.player_id}]" if counts[p.site_id, p.player] > 1 else p.player for p in points}
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # pylint: disable=invalid-name  # noqa: N802 - Qt override
        return 0 if parent.isValid() else len(self.points)

    def columnCount(self, parent=QModelIndex()) -> int:  # pylint: disable=invalid-name  # noqa: N802 - Qt override
        return 0 if parent.isValid() else 7

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # pylint: disable=invalid-name  # noqa: N802 - Qt override
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Vertical:
            return section + 1
        return [_("Site"), _("Player"), _("Hero"), _("Hands"), axis_label(self.axis_x), axis_label(self.axis_y),
                _("Opportunities (X / Y)")][section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        p = self.points[index.row()]
        values = (p.site, self.names[p.key], _("Yes") if p.hero else _("No"), p.hands, p.value(self.axis_x), p.value(self.axis_y),
                  f"{p.opportunities(self.axis_x)} / {p.opportunities(self.axis_y)}")
        value = values[index.column()]
        return "—" if value is None else f"{value:.2f}" if isinstance(value, float) else str(value)

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        def key(p):
            values = (p.site, p.player, p.hero, p.hands, p.value(self.axis_x), p.value(self.axis_y),
                      (p.opportunities(self.axis_x), p.opportunities(self.axis_y)))
            value = values[column]
            return value is None, value if value is not None else 0, p.key

        self.beginResetModel()
        self.points.sort(key=key, reverse=order == Qt.SortOrder.DescendingOrder)
        self.endResetModel()


def make_plot(on_points: Callable, on_rectangle: Callable) -> Any:
    """Create a single scatter item with an optional drag selection."""
    try:
        import pyqtgraph as pg
    except ImportError:
        return None

    class SelectionView(pg.ViewBox):  # pylint: disable=invalid-name
        def __init__(self):
            super().__init__()
            self.band = None

        def mouseDragEvent(self, event, axis=None):  # pylint: disable=invalid-name  # noqa: N802 - Qt override
            if event.button() != Qt.MouseButton.LeftButton:
                super().mouseDragEvent(event, axis=axis)
                return
            event.accept()
            first = self.mapSceneToView(event.buttonDownScenePos())
            last = self.mapSceneToView(event.scenePos())
            from PySide6.QtCore import QRectF
            from PySide6.QtWidgets import QGraphicsRectItem

            if self.band is None:
                self.band = QGraphicsRectItem()
                self.band.setPen(pg.mkPen("#6299d5", width=1))
                self.band.setBrush(pg.mkBrush(98, 153, 213, 45))
                self.addItem(self.band, ignoreBounds=True)
            self.band.setRect(QRectF(first, last).normalized())
            if event.isFinish():
                self.removeItem(self.band)
                self.band = None
                on_rectangle((min(first.x(), last.x()), max(first.x(), last.x()),
                              min(first.y(), last.y()), max(first.y(), last.y())))

    plot = pg.PlotWidget(viewBox=SelectionView())
    plot.setMinimumHeight(160)
    plot.setMenuEnabled(False)
    dots = pg.ScatterPlotItem(size=7, pen=pg.mkPen("#4b8fc9", width=1), brush=pg.mkBrush(71, 143, 208, 215), pxMode=True)
    selected = pg.ScatterPlotItem(size=11, pen=pg.mkPen("#e9a23b", width=2), brush=None, pxMode=True)
    selected.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
    plot.addItem(dots)
    plot.addItem(selected)
    dots.sigClicked.connect(lambda _item, points: on_points([p.data() for p in points]))
    plot.dots, plot.selected = dots, selected
    return plot


class PlayerScatterDialog(QDialog):  # pylint: disable=invalid-name,too-many-instance-attributes
    """A standalone Research view over completed UTC days."""

    def __init__(self, db: Any, open_hands: Callable[[list[int]], Any], parent: QWidget | None = None,
                 settings: QSettings | None = None) -> None:
        super().__init__(parent)
        self.db, self.open_hands = db, open_hands
        self.settings = settings if settings is not None else QSettings("fpdb", "player-scatter")
        self.serial = 0
        self.jobs: dict[int, tuple[ScatterWorker, str]] = {}
        self.latest: dict[str, int] = {}
        self.points: list[scatter.PlayerPoint] = []
        self.scope: scatter.ScatterScope | None = None
        self.axis_x, self.axis_y = "vpip", "bb100"
        self.selected_keys: set[tuple[int, int]] = set()
        self.hand_key: tuple[int, int] | None = None
        self.hand_ids: list[int] = []
        self.hand_offset = 0
        self.closing = False
        self.setWindowTitle(_("Player scatter plot"))
        self.resize(960, 720)
        self._build_ui()
        self._submit("catalog", lambda owner, _cancel: scatter.available_games(owner))

    def _build_ui(self) -> None:
        self.game = QComboBox()
        self.x_axis, self.y_axis = QComboBox(), QComboBox()
        for axis in scatter.AXES:
            self.x_axis.addItem(axis_label(axis), axis)
            self.y_axis.addItem(axis_label(axis), axis)
        self.y_axis.setCurrentIndex(self.y_axis.findData("bb100"))
        today = datetime.now(UTC).date()
        yesterday = QDate(today.year, today.month, today.day).addDays(-1)
        self.through = QDateEdit(yesterday)
        self.through.setCalendarPopup(True)
        self.through.setMaximumDate(yesterday)
        self.start = QDateEdit()
        self.start.setCalendarPopup(True)
        self.start.setMinimumDate(QDate(1900, 1, 1))
        self.start.setMaximumDate(yesterday)
        self.start.setSpecialValueText(_("Any date"))
        self.start.setDate(self.start.minimumDate())
        self.through.dateChanged.connect(self.start.setMaximumDate)
        self.min_hands, self.min_opportunities = QSpinBox(), QSpinBox()
        for control in (self.min_hands, self.min_opportunities):
            control.setRange(0, 1000000)
            control.setValue(20)
        form = QFormLayout()
        for name, widget in ((_("Cash game"), self.game), (_("From (UTC)"), self.start),
                             (_("Through (completed UTC day)"), self.through),
                             (_("X axis"), self.x_axis), (_("Y axis"), self.y_axis),
                             (_("Minimum hands"), self.min_hands), (_("Minimum opportunities"), self.min_opportunities)):
            form.addRow(name, widget)
        self.run_button = QPushButton(_("Run"))
        self.save_button = QPushButton(_("Save settings"))
        self.export_button = QPushButton(_("Export anonymous CSV…"))
        self.clear_button = QPushButton(_("Clear selection"))
        self.run_button.clicked.connect(self.run)
        self.save_button.clicked.connect(self.save_settings)
        self.export_button.clicked.connect(self.export)
        self.clear_button.clicked.connect(lambda: self.select_keys(set()))
        self.actions = QGridLayout()
        self.action_buttons = (self.run_button, self.save_button, self.export_button, self.clear_button)
        self.action_columns = 0
        self._arrange_actions(2)
        self._build_visuals(form, self.actions)

    def _arrange_actions(self, columns: int) -> None:
        if self.action_columns == columns:
            return
        self.action_columns = columns
        for button in self.action_buttons:
            self.actions.removeWidget(button)
        for index, button in enumerate(self.action_buttons):
            self.actions.addWidget(button, index // columns, index % columns)

    def resizeEvent(self, event) -> None:  # pylint: disable=invalid-name  # noqa: N802 - Qt override
        super().resizeEvent(event)
        if hasattr(self, "action_buttons"):
            self._arrange_actions(4 if event.size().width() >= 850 else 2)

    def _build_visuals(self, form: QFormLayout, actions: QGridLayout) -> None:
        self.status = QLabel(_("Post-session cash results. Select a point or drag a rectangle to filter the table."))
        self.status.setWordWrap(True)
        self.plot = make_plot(self.select_keys, self.select_rectangle)
        self.refresh_theme()
        self.model = PlayerTable()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        for column, width in enumerate((140, 160, 80, 90, 200, 220, 220)):
            self.table.setColumnWidth(column, width)
        self.table.selectionModel().selectionChanged.connect(self._table_selected)
        self.hands = QListWidget()
        self.previous = QPushButton(_("Previous page"))
        self.next = QPushButton(_("Next page"))
        self.open_button = QPushButton(_("Open selected hand"))
        self.previous.clicked.connect(lambda: self._load_hands(self.hand_offset - 100))
        self.next.clicked.connect(lambda: self._load_hands(self.hand_offset + 100))
        self.open_button.clicked.connect(self._open_selected)
        self.hands.itemDoubleClicked.connect(lambda _item: self._open_selected())
        paging = QHBoxLayout()
        for button in (self.previous, self.next, self.open_button):
            paging.addWidget(button)
        drill = QWidget()
        drill_layout = QVBoxLayout(drill)
        drill_layout.addWidget(QLabel(_("Source hands")))
        drill_layout.addWidget(self.hands)
        drill_layout.addLayout(paging)
        self._build_layout(form, actions, drill)

    def _build_layout(self, form: QFormLayout, actions: QGridLayout, drill: QWidget) -> None:
        self.details = QTabWidget()
        self.details.addTab(self.table, _("Player table"))
        self.details.addTab(drill, _("Source hands"))
        self.table.doubleClicked.connect(lambda _index: self.details.setCurrentIndex(1))
        self.split = QSplitter(Qt.Orientation.Vertical)
        if self.plot is not None:
            self.split.addWidget(self.plot)
        else:
            self.split.addWidget(QLabel(_("Plot unavailable. Use the player table.")))
        self.split.addWidget(self.details)
        self.split.setSizes([300, 240])
        self.filters_toggle = QPushButton(_("Filters and axes"))
        self.filters_toggle.setCheckable(True)
        self.filters_toggle.setChecked(True)
        self.filter_area = QScrollArea()
        self.filter_area.setWidgetResizable(True)
        self.filter_area.setMaximumHeight(200)
        form_widget = QWidget()
        form_widget.setLayout(form)
        self.filter_area.setWidget(form_widget)
        self.filters_toggle.toggled.connect(self.filter_area.setVisible)
        layout = QVBoxLayout(self)
        layout.addWidget(self.filters_toggle)
        layout.addWidget(self.filter_area)
        layout.addLayout(actions)
        layout.addWidget(self.status)
        layout.addWidget(self.split, 1)
        for control in (self.game, self.x_axis, self.y_axis):
            control.currentIndexChanged.connect(self._dirty)
        self.through.dateChanged.connect(self._dirty)
        self.start.dateChanged.connect(self._dirty)
        self.min_hands.valueChanged.connect(self._dirty)
        self.min_opportunities.valueChanged.connect(self._dirty)
        self.export_button.setEnabled(False)
        self._clear_hands()

    def refresh_theme(self, _colors=None, _theme_colors=None) -> None:
        if self.plot is not None:
            from .ring_stats.styles import apply_plot_theme, get_theme_palette

            apply_plot_theme(self.plot, get_theme_palette())

    def _submit(self, kind: str, task: Callable) -> None:
        if old := self.jobs.get(self.latest.get(kind, -1)):
            old[0].cancelled.set()
        self.serial += 1
        worker = ScatterWorker(self.serial, self.db, task)
        self.latest[kind] = self.serial
        self.jobs[self.serial] = (worker, kind)
        worker.signals.done.connect(self._done)
        _LIVE.add(worker)
        QThreadPool.globalInstance().start(worker)

    def _done(self, serial: int, result: Any, error: str) -> None:
        entry = self.jobs.pop(serial, None)
        if not entry:
            return
        _, kind = entry
        if self.closing:
            if not self.jobs:
                super().reject()
            return
        if self.latest.get(kind) != serial:
            return
        if error:
            self.status.setText(error)
        elif kind == "catalog":
            self._catalog_loaded(result)
        elif kind == "points":
            self._points_loaded(result)
        elif kind == "hands":
            self.hand_ids = result
            self.hands.clear()
            self.hands.addItems([str(hid) for hid in result])
            self.previous.setEnabled(self.hand_offset > 0)
            self.next.setEnabled(len(result) == 100)
            self.open_button.setEnabled(bool(result))
            if result:
                self.hands.setCurrentRow(0)

    def _catalog_loaded(self, games: list[tuple]) -> None:
        for game in games:
            self.game.addItem(f"{game[0]} · {game[1]} · {game[2]} · {game[3]} max · ante {game[4]}", game)
        if not games:
            self.status.setText(_("No compatible cash games found."))
        self.run_button.setEnabled(bool(games))
        self._restore_settings()

    def _dirty(self, *_args) -> None:
        for kind in ("points", "hands"):
            serial = self.latest.pop(kind, None)
            if serial in self.jobs:
                self.jobs[serial][0].cancelled.set()
        self.scope = None
        self.points = []
        self.selected_keys.clear()
        self.model.set_points([], self.x_axis.currentData(), self.y_axis.currentData())
        if self.plot is not None:
            self.plot.dots.clear()
            self.plot.selected.clear()
        self.export_button.setEnabled(False)
        self._clear_hands()

    def current_scope(self) -> scatter.ScatterScope:
        game = self.game.currentData()
        if not game:
            raise ValueError("Choose a compatible cash game")
        return scatter.ScatterScope(game[0], game[1], game[2], self.through.date().toPython(),
                                    start=None if self.start.date() == self.start.minimumDate() else self.start.date().toPython(),
                                    min_hands=self.min_hands.value(), min_opportunities=self.min_opportunities.value(),
                                    max_seats=game[3], ante=game[4])

    def run(self) -> None:
        try:
            scope = self.current_scope()
            scope.bounds()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self._dirty()
        self.scope = scope
        self.axis_x, self.axis_y = self.x_axis.currentData(), self.y_axis.currentData()
        self.status.setText(_("Loading players…"))
        self.filters_toggle.setChecked(False)
        self._submit("points", lambda db, cancel: scatter.player_points(db, scope, cancel))

    def _points_loaded(self, points: list[scatter.PlayerPoint]) -> None:
        if self.scope is None:
            return
        self.points = [p for p in points if p.eligible(self.scope, self.axis_x, self.axis_y)]
        if self.plot is not None:
            self.plot.setLabel("bottom", axis_label(self.axis_x))
            self.plot.setLabel("left", axis_label(self.axis_y))
            self.plot.dots.setData([{"pos": (p.value(self.axis_x), p.value(self.axis_y)), "data": p.key} for p in self.points])
            self.plot.enableAutoRange()
        self.select_keys(set())
        self.export_button.setEnabled(bool(self.points))
        self.status.setText(_("Showing %(shown)s of %(total)s players with sufficient samples.") %
                            {"shown": len(self.points), "total": len(points)})

    def select_keys(self, keys) -> None:
        self.selected_keys = set(keys)
        points = [p for p in self.points if not keys or p.key in self.selected_keys]
        self.model.set_points(points, self.axis_x, self.axis_y)
        if self.plot is not None:
            selected = [p for p in self.points if p.key in self.selected_keys]
            self.plot.selected.setData([{"pos": (p.value(self.axis_x), p.value(self.axis_y))} for p in selected])
        self._clear_hands()
        if keys and points:
            self.table.selectRow(0)

    def select_rectangle(self, bounds) -> None:
        if self.scope is not None:
            keys = scatter.rectangle(self.points, self.scope, self.axis_x, self.axis_y, bounds)
            if keys:
                self.select_keys(keys)
            else:
                self.status.setText(_("No points in the selected rectangle."))

    def _clear_hands(self) -> None:
        serial = self.latest.pop("hands", None)
        if serial in self.jobs:
            self.jobs[serial][0].cancelled.set()
        self.hand_key = None
        self.hand_ids = []
        self.hand_offset = 0
        self.hands.clear()
        for button in (self.previous, self.next, self.open_button):
            button.setEnabled(False)

    def _table_selected(self, *_args) -> None:
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            self._clear_hands()
            return
        if self.scope is None:
            return
        self.hand_key = self.model.points[indexes[0].row()].key
        self._load_hands(0)

    def _load_hands(self, offset: int) -> None:
        if self.scope is None or self.hand_key is None or offset < 0:
            return
        scope, key = self.scope, self.hand_key
        self.hand_offset = offset
        self.hands.clear()
        self.hand_ids = []
        self.open_button.setEnabled(False)
        self._submit("hands", lambda db, _cancel: scatter.source_hands(db, scope, key, offset))

    def _open_selected(self) -> None:
        row = self.hands.currentRow()
        if 0 <= row < len(self.hand_ids):
            self.open_hands([self.hand_ids[row]])

    def save_settings(self) -> None:
        if not self.game.currentData():
            return
        data = {"version": 1, "game": self.game.currentData(), "through": self.through.date().toString(Qt.DateFormat.ISODate),
                "start": self.start.date().toString(Qt.DateFormat.ISODate),
                "x": self.x_axis.currentData(), "y": self.y_axis.currentData(),
                "min_hands": self.min_hands.value(), "min_opportunities": self.min_opportunities.value()}
        self.settings.setValue("layout", json.dumps(data))
        self.status.setText(_("Scatter settings saved."))

    def _restore_settings(self) -> None:
        try:
            data = json.loads(self.settings.value("layout", "{}"))
            if data.get("version") != 1:
                return
            game = tuple(data["game"])
            index = next(i for i in range(self.game.count()) if self.game.itemData(i) == game)
            x, y = data["x"], data["y"]
            if x not in scatter.AXES or y not in scatter.AXES:
                return
            day = QDate.fromString(data["through"], Qt.DateFormat.ISODate)
            if not day.isValid() or day > self.through.maximumDate():
                return
            self.game.setCurrentIndex(index)
            self.x_axis.setCurrentIndex(self.x_axis.findData(x))
            self.y_axis.setCurrentIndex(self.y_axis.findData(y))
            self.through.setDate(day)
            start = QDate.fromString(data.get("start", "1900-01-01"), Qt.DateFormat.ISODate)
            if start.isValid() and start <= day:
                self.start.setDate(start)
            self.min_hands.setValue(int(data["min_hands"]))
            self.min_opportunities.setValue(int(data["min_opportunities"]))
        except (ValueError, KeyError, TypeError, StopIteration):
            return

    def export(self) -> None:
        if self.scope is None or not self.points:
            return
        path, _filter = QFileDialog.getSaveFileName(self, _("Export anonymous CSV…"), "players.csv", "CSV (*.csv)")
        if path:
            points = [p for p in self.points if not self.selected_keys or p.key in self.selected_keys]
            try:
                scatter.export_anonymous(Path(path), points, self.axis_x, self.axis_y)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, _("Export anonymous CSV…"), str(exc))

    def reject(self) -> None:
        if self.jobs:
            self.closing = True
            for worker, _kind in self.jobs.values():
                worker.cancelled.set()
            self.setEnabled(False)
            return
        super().reject()

    def stop(self) -> None:
        """Join outstanding reads before the owning Research tab closes its DB."""
        self.closing = True
        workers = [worker for worker, _kind in self.jobs.values()]
        for worker in workers:
            worker.cancelled.set()
        for worker in workers:
            worker.finished.wait()
        self.jobs.clear()
        super().reject()

    def closeEvent(self, event) -> None:  # pylint: disable=invalid-name  # noqa: N802 - Qt override
        if self.jobs:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)
