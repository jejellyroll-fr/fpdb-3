"""Show stake composition and choose a comparable shared stake."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency, format_number
from fpdb_3_legacy.longitudinal_stakes import StakeIdentity, StakeMix, StakeVolume


def stake_label(key: StakeIdentity | None) -> str:
    if key is None:
        return _("Unknown identity")
    form = _("Tournament") if key.tournament else _("Cash")
    blind = format_currency(key.big_blind / 100, key.currency)
    seats, room = _("seats"), _("Room")
    return (f"{key.game} · {key.limit_type} · BB {blind} {key.currency} · {form} · {key.max_seats} {seats} · "
            f"{room} #{key.site_id}")


def volume_cells(volume: StakeVolume | None) -> tuple[str, str, str]:
    if volume is None:
        return (_("Absent"), "—", "—")
    profit = "—" if volume.profit_bb is None else format_number(volume.profit_bb, 2, show_plus=True)
    rate = "—" if volume.bb_per_100 is None else format_number(volume.bb_per_100, 2, show_plus=True)
    return (f"{format_number(volume.hands, 0)} · {format_number(volume.share * 100, 1)}%", profit, rate)


class StakeComparisonWidget(QWidget):
    """Keep the all-stake composition visible while a shared scope is applied."""

    scopeChanged = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.scope = QComboBox()
        self.scope.setAccessibleName(_("Stake scope for both periods"))
        layout.addWidget(self.scope)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([_("Stake and room"), _("A hands / share"), _("A bb"), _("A bb/100"),
                                              _("B hands / share"), _("B bb"), _("B bb/100")])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setMaximumHeight(180)
        layout.addWidget(self.table)
        self.scope.currentIndexChanged.connect(self._scope_changed)
        self.hide()

    def _scope_changed(self, *_args) -> None:
        self.scopeChanged.emit(self.scope.currentData())

    def clear_mix(self) -> None:
        self.scope.blockSignals(True)
        self.scope.clear()
        self.scope.blockSignals(False)
        self.table.setRowCount(0)
        self.note.clear()
        self.hide()

    def set_mix(self, mix: tuple[StakeMix, ...]) -> None:
        self.scope.blockSignals(True)
        self.scope.clear()
        self.scope.addItem(_("All stakes"))
        for item in mix:
            if item.comparable:
                self.scope.addItem(stake_label(item.key), item.key)
        self.scope.blockSignals(False)
        self.note.setText(_("Composition across all stakes. Only identities present in both periods can be compared. "
                            "Room, game, limit, currency, format and table size must match."))
        self.table.setRowCount(len(mix))
        for row, item in enumerate(mix):
            label = stake_label(item.key)
            if not item.comparable:
                label += " · " + _("Not comparable")
            values = (label, *volume_cells(item.before), *volume_cells(item.after))
            for col, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if col:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, col, cell)
        self.show()
