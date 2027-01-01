"""Accessible, responsive position report. Rendering uses the last applied result only."""

from __future__ import annotations

from typing import Any, cast

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.ring_stats.base import DbWorker
from fpdb_3_legacy.ring_stats.dashboard_metrics import bb_per_100
from fpdb_3_legacy.ring_stats.money import add_by_currency
from fpdb_3_legacy.ring_stats.styles import get_theme_palette


def display_role(role: str) -> str:
    """Translate presentation labels without changing the selection key."""
    translated_seats = _('seats')
    translated_players = _('players')
    return (role.replace("Unclassified", _("Unclassified"))
            .replace(" players · ", f" {translated_players} · ")
            .replace("-seat · ", f" {translated_seats} · "))


def position_total(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine sufficient statistics without pooling currencies."""
    total: dict[str, Any] = {"n": 0, "net_by_currency": {}, "dashboard_bb_sum": 0.0,
                             "dashboard_bb_hands": 0}
    for metric in ("vpip", "pfr"):
        for part in ("hits", "chances", "covered"):
            total[f"{metric}_{part}"] = 0
    for row in rows:
        total["n"] += row["n"]
        for metric in ("vpip", "pfr"):
            for part in ("hits", "chances", "covered"):
                total[f"{metric}_{part}"] += row[f"{metric}_{part}"]
        for currency, amount in row["net_by_currency"].items():
            add_by_currency(total["net_by_currency"], currency, amount)
        total["dashboard_bb_sum"] += row.get("dashboard_bb_sum") or 0
        total["dashboard_bb_hands"] += row.get("dashboard_bb_hands") or 0
    for metric in ("vpip", "pfr"):
        chances = total[f"{metric}_chances"]
        total[metric] = 100 * total[f"{metric}_hits"] / chances if chances else None
    total["bb_per_100"] = bb_per_100([(total["dashboard_bb_sum"], total["dashboard_bb_hands"])],
                                      ["dashboard_bb_sum", "dashboard_bb_hands"])
    return total


class PositionBarDelegate(QStyledItemDelegate):
    """Draw a bar in its own column, keeping values and labels outside it."""

    def paint(self, painter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        opt.text = ""
        super().paint(painter, opt, index)
        value, maximum, signed = (index.data(Qt.ItemDataRole.UserRole + i) for i in range(3))
        if value is None or not maximum:
            return
        colors = get_theme_palette()
        rect = QRectF(option.rect).adjusted(6, 8, -6, -8)
        origin = rect.center().x() if signed else rect.left()
        span = rect.width() / 2 if signed else rect.width()
        end = origin + span * max(-1, min(1, value / maximum))
        bar = QRectF(min(origin, end), rect.top(), abs(end - origin), rect.height())
        color = colors.get("graph_down", "#d65b60") if value < 0 else colors.get("accent", "#319795")
        painter.save()
        painter.fillRect(bar, QColor(color))
        if signed:
            painter.setPen(QColor(colors.get("muted_text", "#888888")))
            painter.drawLine(int(origin), int(rect.top()), int(origin), int(rect.bottom()))
        painter.restore()


class PositionTable(QWidget):
    """Draw the report table behind its accessible seat buttons."""

    def paintEvent(self, _event) -> None:  # pylint: disable=invalid-name
        colors = get_theme_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(colors.get("border", "#708090")), 2))
        painter.setBrush(QColor(colors.get("sidebar_panel", "#263846")))
        w, h = self.width(), self.height()
        painter.drawEllipse(QRectF(w * .15, h * .22, w * .70, h * .56))
        painter.end()


class PositionalTab(QWidget):
    """Share one role selection between the table, comparison and details."""

    selection_changed = Signal(str)
    hands_requested = Signal(str, str, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.position_stats: dict[str, dict] = {}
        self.selected_role = ""
        self._restore_role = ""
        self._buttons: dict[str, QPushButton] = {}
        self._seat_context: tuple[int | None, str | None, int | None] | None = None
        self._updating = False
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        controls.addWidget(QLabel(_("Metric")))
        self.metric_combo = QComboBox()
        self.metric_combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.metric_combo.currentIndexChanged.connect(self._render)
        controls.addWidget(self.metric_combo)
        controls.addStretch()
        root.addLayout(controls)
        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        root.addLayout(self.body, 1)
        self.table_widget = PositionTable()
        self.seats = QGridLayout(self.table_widget)
        for i in range(4):
            self.seats.setRowStretch(i, 1)
            self.seats.setColumnStretch(i, 1)
        self.body.addWidget(self.table_widget, 1)
        self.comparison = QTableWidget(0, 6)
        self.comparison.setHorizontalHeaderLabels([_("Position"), _("Value"), _("Scale"), "VPIP", "PFR", _("Hands")])
        self.comparison.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.comparison.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.comparison.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.comparison.setTabKeyNavigation(False)
        self.comparison.setItemDelegateForColumn(2, PositionBarDelegate(self.comparison))
        self.comparison.verticalHeader().hide()
        self.comparison.horizontalHeader().setStretchLastSection(False)
        self.comparison.horizontalHeader().setSectionResizeMode(2, self.comparison.horizontalHeader().ResizeMode.Stretch)
        self.comparison.itemSelectionChanged.connect(self._row_selected)
        self.body.addWidget(self.comparison, 1)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.detail)
        actions = QHBoxLayout()
        self.view_hands = QPushButton(_("View hands"))
        self.view_hands.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.view_hands.clicked.connect(self._request_hands)
        actions.addWidget(self.view_hands)
        actions.addStretch()
        root.addLayout(actions)
        self._set_metrics()
        self.view_hands.setEnabled(False)

    def _request_hands(self) -> None:
        if self.selected_role:
            metric, currency = self.metric_combo.currentData() or ("bb_per_100", "")
            self.hands_requested.emit(self.selected_role, metric, currency)

    def _set_metrics(self) -> None:
        translated_net = _('Net')
        translated_unknown_currency = _('Unknown currency')
        current = self.metric_combo.currentData()
        self.metric_combo.blockSignals(True)
        self.metric_combo.clear()
        for label, key in [(_("bb/100"), ("bb_per_100", "")), (_("VPIP"), ("vpip", "")), (_("PFR"), ("pfr", ""))]:
            self.metric_combo.addItem(label, key)
        currencies = sorted({c for row in self.position_stats.values() for c in row["net_by_currency"]})
        for currency in currencies:
            self.metric_combo.addItem(f'{translated_net} · {currency or translated_unknown_currency}', ("net", currency))
        idx = self.metric_combo.findData(current)
        self.metric_combo.setCurrentIndex(max(0, idx))
        self.metric_combo.blockSignals(False)

    def detect_table_size(self, position_stats: dict[str, dict]) -> int:
        sizes = {v.get("position_seats") for v in position_stats.values()}
        size = next(iter(sizes), 0)
        return cast(int, size) if len(sizes) == 1 and size in range(2, 11) else 0

    def map_positions_to_layout(self, position_stats: dict[str, dict], table_size: int) -> dict[str, dict]:
        return dict(position_stats)

    def update_position_data(self, position_stats: dict[str, dict]) -> None:
        self.position_stats = position_stats
        if self._restore_role in position_stats:
            self.selected_role = self._restore_role
        if position_stats:
            self._restore_role = ""
        if self.selected_role not in position_stats:
            self.selected_role = next(iter(position_stats), "")
        self._set_metrics()
        self._render()

    def clear_positions(self) -> None:
        self._restore_role = self.selected_role
        self.update_position_data({})

    def _value(self, row: dict) -> float | None:
        metric, currency = self.metric_combo.currentData() or ("bb_per_100", "")
        return row["net_by_currency"].get(currency) if metric == "net" else row.get(metric)

    @staticmethod
    def _number(value: float | None, suffix: str = "") -> str:
        return "—" if value is None else f"{value:.2f}{suffix}" if suffix.startswith(" ") and suffix != " bb/100" else f"{value:.1f}{suffix}"

    def _render(self, *args) -> None:
        self._updating = True
        try:
            rows = self.position_stats
            metric, currency = self.metric_combo.currentData() or ("bb_per_100", "")
            suffix = "%" if metric in ("vpip", "pfr") else (f" {currency}" if metric == "net" else " bb/100")
            values = [self._value(row) for row in rows.values()]
            maximum = 100 if metric in ("vpip", "pfr") else max((abs(v) for v in values if v is not None), default=0)
            self.comparison.setRowCount(len(rows))
            for i, (role, row) in enumerate(rows.items()):
                value = self._value(row)
                cells = [display_role(role), self._number(value, suffix), "", self._number(row.get("vpip"), "%"),
                         self._number(row.get("pfr"), "%"), str(row["n"])]
                for col, label in enumerate(cells):
                    item = QTableWidgetItem(label)
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, role)
                    if col == 2:
                        for offset, data in enumerate((value, maximum, metric not in ("vpip", "pfr"))):
                            item.setData(Qt.ItemDataRole.UserRole + offset, data)
                    self.comparison.setItem(i, col, item)
            for col in (0, 1, 3, 4, 5):
                self.comparison.resizeColumnToContents(col)
                self.comparison.setColumnWidth(col, self.comparison.columnWidth(col) + 12)
            self._build_seats()
            self._select(self.selected_role, emit=False)
            self._adapt()
        finally:
            self._updating = False

    def _build_seats(self) -> None:
        translated_players = _('players')
        translated_seats = _('seats')
        translated_all_positions = _('All positions')
        translated_hands = _('hands')
        while self.seats.count():
            item = self.seats.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._buttons = {}
        selected = self.position_stats.get(self.selected_role, {})
        size = selected.get("position_seats")
        base = selected.get("position_base")
        capacity = selected.get("position_capacity")
        self._seat_context = (size, base, capacity)
        if size is None or size not in range(2, 11) or base not in ("hold", "draw"):
            return
        roles = {
            2: ["Btn/SB", "BB"], 3: ["SB", "BB", "Btn"], 4: ["SB", "BB", "CO", "Btn"],
            5: ["SB", "BB", "UTG", "CO", "Btn"], 6: ["SB", "BB", "UTG", "MP", "CO", "Btn"],
            7: ["SB", "BB", "UTG", "MP", "HJ", "CO", "Btn"],
            8: ["SB", "BB", "UTG", "UTG+1", "MP", "HJ", "CO", "Btn"],
            9: ["SB", "BB", "UTG", "UTG+1", "MP", "MP+1", "HJ", "CO", "Btn"],
            10: ["SB", "BB", "UTG", "UTG+1", "UTG+2", "MP", "MP+1", "HJ", "CO", "Btn"],
        }[size]
        context_rows = {k: r for k, r in self.position_stats.items()
                        if r.get("position_seats") == size and r.get("position_base") == base
                        and r.get("position_capacity") == capacity}
        visible = {r.get("role", k): k for k, r in context_rows.items()}
        coords = [(3, 0), (2, 0), (0, 0), (0, 1), (0, 2), (0, 3), (1, 3), (2, 3), (3, 3), (3, 2)]
        if size < 4:
            coords = [(3, 0), (0, 1), (3, 3)] if size == 3 else [(3, 2), (0, 1)]
        for role, (y, x) in zip(roles, coords):
            if role not in visible:
                placeholder = QLabel(f"{role} · —")
                placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.seats.addWidget(placeholder, y, x)
                continue
            key = visible[role]
            button = QPushButton(f"{role}\n{self._number(self._value(self.position_stats[key]))}")
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.installEventFilter(self)
            button.setAccessibleName(key)
            accent = get_theme_palette().get("accent", "#319795")
            button.setStyleSheet(f"QPushButton:checked {{ border: 2px solid {accent}; }} "
                                 f"QPushButton:focus {{ border: 2px solid {accent}; }}")
            button.clicked.connect(lambda checked=False, k=key: self._select(k))
            self._buttons[key] = button
            self.seats.addWidget(button, y, x)
        total = position_total(list(context_rows.values()))
        metric, currency = self.metric_combo.currentData() or ("bb_per_100", "")
        unit = "%" if metric in ("vpip", "pfr") else (f" {currency}" if metric == "net" else " bb/100")
        center = QLabel(f'{size} {translated_players} · {capacity or "—"} {translated_seats}\n{translated_all_positions}\n'
                        f'{self._number(self._value(total), unit)}\n{total["n"]} {translated_hands}')
        center.setStyleSheet("color: " + get_theme_palette().get("text", "#edf2f7") + ";")
        center.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center.setWordWrap(True)
        self.seats.addWidget(center, 1, 1, 2, 2)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802  # pylint: disable=invalid-name
        if event.type() == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down
        ):
            keys = list(self._buttons)
            current = next((i for i, key in enumerate(keys) if self._buttons[key] is watched), None)
            if current is not None:
                # Seats follow table order around the table.
                step = 1 if event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down) else -1
                key = keys[(current + step) % len(keys)]
                self._buttons[key].setFocus()
                self._select(key)
                return True
        return super().eventFilter(watched, event)

    def _select(self, role: str, *, emit: bool = True) -> None:
        translated_hands = _('hands')
        translated_known = _('known')
        if role and role not in self.position_stats:
            return
        changed = role != self.selected_role
        self.selected_role = role
        was_updating = self._updating
        self._updating = True
        row = self.position_stats.get(role)
        if row and (row.get("position_seats"), row.get("position_base"), row.get("position_capacity")) != self._seat_context:
            self._build_seats()
            self._adapt()
        for key, button in self._buttons.items():
            button.setChecked(key == role)
        for i in range(self.comparison.rowCount()):
            if self.comparison.item(i, 0).data(Qt.ItemDataRole.UserRole) == role:
                self.comparison.selectRow(i)
                break
        self.view_hands.setEnabled(bool(row and row.get("position_seats") and row.get("position_base")))
        if row:
            self.detail.setText(f'{display_role(role)} · {row["n"]} {translated_hands} · ' + " · ".join(
                f'{m.upper()}: {self._number(row.get(m), "%")} ({row[m + "_hits"]}/{row[m + "_chances"]}, '
                f'{row[m + "_covered"]}/{row["n"]} {translated_known})' for m in ("vpip", "pfr")))
            self.detail.setText(self.detail.text() + f' · bb/100: {self._number(row.get("bb_per_100"))} '
                                f'({row["dashboard_bb_hands"]}/{row["n"]} {translated_hands})')
        else:
            self.detail.clear()
        self._updating = was_updating
        if changed and emit:
            self.selection_changed.emit(role)

    def _row_selected(self) -> None:
        if not self._updating and self.comparison.currentRow() >= 0:
            item = self.comparison.item(self.comparison.currentRow(), 0)
            if item:
                self._select(item.data(Qt.ItemDataRole.UserRole))

    def _adapt(self) -> None:
        width = self.width()
        has_table = bool(self._buttons)
        compact = width < 850 or self.height() < 500
        self.table_widget.setVisible(has_table and not compact)
        self.comparison.setColumnHidden(2, compact)
        self.body.setDirection(QBoxLayout.Direction.LeftToRight if width >= 1050 else QBoxLayout.Direction.TopToBottom)

    # pylint: disable-next=invalid-name
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._adapt()

    def refresh_theme(self, colors=None, theme_colors=None) -> None:
        self._render()
        self.table_widget.update()


class PositionHandsDialog(QDialog):  # pylint: disable=too-many-instance-attributes
    """A local, paged view of the exact applied position population."""

    def __init__(self, db, source_factory, is_current, open_replay, role, metric, parent=None) -> None:
        translated_source_hands = _('Source hands')
        translated_position = _('Position')
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f'{translated_source_hands} · {display_role(role)}')
        self.resize(620, 420)
        self.db = db
        self.source_factory = source_factory
        self.is_current = is_current
        self.open_replay = open_replay
        self.serial = 0
        self.offset = 0
        self.page_size = 100
        self._closed = False
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f'{translated_position} · {display_role(role)}'))
        self.subset = QComboBox()
        for label, key in [(_("All hands"), "all"), (_("VPIP opportunities"), "vpip_chance"),
                           (_("PFR opportunities"), "pfr_chance"), (_("VPIP"), "vpip"),
                           (_("PFR"), "pfr"), (_("VPIP without a raise"), "vpip_no_raise")]:
            self.subset.addItem(label, key)
        self.subset.setCurrentIndex(max(0, self.subset.findData(metric)))
        self.order = QComboBox()
        self.order.addItem(_("Newest first"), True)
        self.order.addItem(_("Oldest first"), False)
        controls = QHBoxLayout()
        controls.addWidget(self.subset)
        controls.addWidget(self.order)
        layout.addLayout(controls)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([_("Hand ID"), _("Player ID"), _("Site")])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.installEventFilter(self)
        self.table.itemDoubleClicked.connect(lambda _item: self._activate())
        layout.addWidget(self.table, 1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        self.previous = QPushButton(_("Previous"))
        self.next = QPushButton(_("Next"))
        self.replay = QPushButton(_("Open in Replayer"))
        reason = _("No study panel can preserve this exact position and applied report scope. Use the source hands list.")
        explanation = QLabel(reason)
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.previous.clicked.connect(lambda: self._step(-1))
        self.next.clicked.connect(lambda: self._step(1))
        self.replay.clicked.connect(self._activate)
        for button in (self.previous, self.next, self.replay):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.subset.currentIndexChanged.connect(self._reset)
        self.order.currentIndexChanged.connect(self._reset)
        self.table.itemSelectionChanged.connect(lambda: self.replay.setEnabled(self.table.currentRow() >= 0))
        self._load()

    def _reset(self, *args) -> None:
        self.offset = 0
        self._load()

    def _step(self, direction: int) -> None:
        self.offset = max(0, self.offset + direction * self.page_size)
        self._load()

    def _load(self) -> None:
        self.serial += 1
        self.table.setRowCount(0)
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.replay.setEnabled(False)
        if not self.is_current():
            self.note.setText(_("The applied selection has changed. Select the position again."))
            return
        try:
            sql = self.source_factory(self.subset.currentData(), self.page_size + 1, self.offset, self.order.currentData())
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        self.note.setText(_("Loading hands…"))
        worker = DbWorker(self.db, str(self.serial), sql)
        worker.finished.connect(self._page_done)
        worker.error.connect(lambda error, serial=self.serial: self._page_error(error, serial))
        worker.start()

    def _page_error(self, error: str, serial: int) -> None:
        if serial == self.serial and not self._closed and self.is_current():
            self.note.setText(error)

    def _page_done(self, serial: str, rows: list, _columns: list) -> None:
        translated_page = _('Page')
        translated_observations = _('observations')
        if self._closed or serial != str(self.serial) or not self.is_current():
            return
        self.table.setRowCount(min(len(rows), self.page_size))
        for i, row in enumerate(rows[:self.page_size]):
            for col, value in enumerate(row):
                item = QTableWidgetItem(str(value))
                item.setData(Qt.ItemDataRole.UserRole, int(value) if col < 2 else str(value))
                self.table.setItem(i, col, item)
        for col in range(self.table.columnCount()):
            self.table.resizeColumnToContents(col)
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(len(rows) > self.page_size)
        self.note.setText(f'{translated_page} {self.offset // self.page_size + 1} · '
                          f'{min(len(rows), self.page_size)} {translated_observations}')

    def _activate(self) -> None:
        if not self.is_current() or self._closed:
            return
        item = self.table.item(self.table.currentRow(), 0)
        if item is not None:
            try:
                self.open_replay(item.data(Qt.ItemDataRole.UserRole))
            except Exception as exc:  # noqa: BLE001 - keep the source selection available
                self.note.setText(str(exc))

    def eventFilter(self, watched, event) -> bool:  # pylint: disable=invalid-name
        if watched is self.table and event.type() == QEvent.Type.KeyPress and event.key() in (
            Qt.Key.Key_Return, Qt.Key.Key_Enter,
        ):
            if not event.isAutoRepeat():
                self._activate()
            return True
        return super().eventFilter(watched, event)

    def done(self, result: int) -> None:
        self._closed = True
        self.serial += 1
        super().done(result)
