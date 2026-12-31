"""Accessible, responsive position report. Rendering uses the last applied result only."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QBoxLayout, QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QStyledItemDelegate, QStyleOptionViewItem, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.ring_stats.dashboard_metrics import bb_per_100
from fpdb_3_legacy.ring_stats.money import add_by_currency
from fpdb_3_legacy.ring_stats.styles import get_theme_palette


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


class PositionalTab(QWidget):
    """Share one role selection between the table, comparison and details."""

    selection_changed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.position_stats: dict[str, dict] = {}
        self.selected_role = ""
        self._restore_role = ""
        self._buttons: dict[str, QPushButton] = {}
        self._updating = False
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        controls.addWidget(QLabel(_("Metric")))
        self.metric_combo = QComboBox()
        self.metric_combo.currentIndexChanged.connect(self._render)
        controls.addWidget(self.metric_combo)
        controls.addStretch()
        root.addLayout(controls)
        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        root.addLayout(self.body, 1)
        self.table_widget = QWidget()
        self.seats = QGridLayout(self.table_widget)
        self.body.addWidget(self.table_widget, 1)
        self.comparison = QTableWidget(0, 6)
        self.comparison.setHorizontalHeaderLabels([_("Position"), _("Value"), _("Scale"), "VPIP", "PFR", _("Hands")])
        self.comparison.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.comparison.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.comparison.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.comparison.setItemDelegateForColumn(2, PositionBarDelegate(self.comparison))
        self.comparison.horizontalHeader().setStretchLastSection(False)
        self.comparison.horizontalHeader().setSectionResizeMode(2, self.comparison.horizontalHeader().ResizeMode.Stretch)
        self.comparison.itemSelectionChanged.connect(self._row_selected)
        self.body.addWidget(self.comparison, 1)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.detail)
        self._set_metrics()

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
        return next(iter(sizes)) if len(sizes) == 1 and next(iter(sizes)) in range(2, 11) else 0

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
        return "—" if value is None else f"{value:.1f}{suffix}"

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
                cells = [role, self._number(value, suffix), "", self._number(row.get("vpip"), "%"),
                         self._number(row.get("pfr"), "%"), str(row["n"])]
                for col, label in enumerate(cells):
                    item = QTableWidgetItem(label)
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, role)
                    if col == 2:
                        for offset, data in enumerate((value, maximum, metric not in ("vpip", "pfr"))):
                            item.setData(Qt.ItemDataRole.UserRole + offset, data)
                    self.comparison.setItem(i, col, item)
            self._build_seats()
            self._select(self.selected_role, emit=False)
            self._adapt()
        finally:
            self._updating = False

    def _build_seats(self) -> None:
        translated_players = _("players")
        translated_seats = _("seats")
        translated_all_positions = _("All positions")
        translated_hands = _("hands")
        translated_all_positions = _('All positions')
        translated_hands = _('hands')
        while self.seats.count():
            item = self.seats.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._buttons = {}
        size = self.detect_table_size(self.position_stats)
        if not size:
            return
        roles = {
            2: ["Btn/SB", "BB"], 3: ["SB", "BB", "Btn"], 4: ["SB", "BB", "CO", "Btn"],
            5: ["SB", "BB", "UTG", "CO", "Btn"], 6: ["SB", "BB", "UTG", "MP", "CO", "Btn"],
            7: ["SB", "BB", "UTG", "MP", "HJ", "CO", "Btn"],
            8: ["SB", "BB", "UTG", "UTG+1", "MP", "HJ", "CO", "Btn"],
            9: ["SB", "BB", "UTG", "UTG+1", "MP", "MP+1", "HJ", "CO", "Btn"],
            10: ["SB", "BB", "UTG", "UTG+1", "UTG+2", "MP", "MP+1", "HJ", "CO", "Btn"],
        }[size]
        visible = {r.get("role", k): k for k, r in self.position_stats.items()}
        coords = [(3, 0), (2, 0), (0, 0), (0, 1), (0, 2), (0, 3), (1, 3), (2, 3), (3, 3), (3, 2)]
        if size < 4:
            coords = [(3, 0), (0, 0), (3, 3)] if size == 3 else [(3, 0), (0, 0)]
        for role, (y, x) in zip(roles, coords):
            if role not in visible:
                placeholder = QLabel(f"{role} · —")
                placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.seats.addWidget(placeholder, y, x)
                continue
            key = visible[role]
            button = QPushButton(f"{role}\n{self._number(self._value(self.position_stats[key]))}")
            button.setCheckable(True)
            button.setAccessibleName(key)
            button.clicked.connect(lambda checked=False, k=key: self._select(k))
            self._buttons[key] = button
            self.seats.addWidget(button, y, x)
        total = position_total(list(self.position_stats.values()))
        center = QLabel(f'{translated_all_positions}\n{self._number(self._value(total))}\n{total["n"]} {translated_hands}')
        center.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center.setWordWrap(True)
        self.seats.addWidget(center, 1, 1, 2, 2)

    def _select(self, role: str, *, emit: bool = True) -> None:
        translated_hands = _("hands")
        translated_known = _("known")
        translated_hands = _('hands')
        translated_known = _('known')
        if role and role not in self.position_stats:
            return
        changed = role != self.selected_role
        self.selected_role = role
        was_updating = self._updating
        self._updating = True
        for key, button in self._buttons.items():
            button.setChecked(key == role)
        for i in range(self.comparison.rowCount()):
            if self.comparison.item(i, 0).data(Qt.ItemDataRole.UserRole) == role:
                self.comparison.selectRow(i)
                break
        row = self.position_stats.get(role)
        if row:
            self.detail.setText(f'{role} · {row["n"]} {translated_hands} · ' + " · ".join(
                f'{m.upper()}: {self._number(row.get(m), "%")} ({row[m + "_hits"]}/{row[m + "_chances"]}, '
                f'{row[m + "_covered"]}/{row["n"]} {translated_known})' for m in ("vpip", "pfr")))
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
        has_table = bool(self._buttons) and len(self._buttons) == len(self.position_stats)
        self.table_widget.setVisible(has_table and width >= 720)
        self.body.setDirection(QBoxLayout.Direction.LeftToRight if width >= 1050 else QBoxLayout.Direction.TopToBottom)

    # pylint: disable-next=invalid-name
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._adapt()

    def refresh_theme(self, colors=None, theme_colors=None) -> None:
        self.comparison.viewport().update()
