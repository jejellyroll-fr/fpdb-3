"""Optional offline projection preview for report views."""

import csv
from decimal import InvalidOperation
from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from fpdb_3_legacy.historical_fx import Rate, RateBook, UnitRule, project_totals, read_rates, read_rules
from fpdb_3_legacy.i18n import gettext as _


class HistoricalFxDialog(QDialog):
    """Preview native amounts without modifying reports or fetching rates."""

    def __init__(self, amounts, parent=None, *, excluded=0):
        super().__init__(parent)
        self.amounts = tuple(amounts)
        self.excluded = excluded
        self.rates: list[Rate] = []
        self.rules: list[UnitRule] = []
        self.setWindowTitle(_("Historical currency projection"))
        self.resize(760, 420)
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.target = QComboBox(self)
        self.target.addItems(["EUR", "USD", "BTC"])
        controls.addWidget(self.target)
        for label, callback in (
            (_("Load rates"), self.load_rates),
            (_("Load unit rules"), self.load_rules),
        ):
            button = QPushButton(label, self)
            button.clicked.connect(callback)
            controls.addWidget(button)
        layout.addLayout(controls)
        self.summary = QLabel(self)
        layout.addWidget(self.summary)
        self.table = QTableWidget(self)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels([_("UTC date"), _("Unit"), _("Amount"), _("Source or reason")])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table)
        self.target.currentTextChanged.connect(self.refresh)
        self.refresh()

    def load_rates(self):
        filename, _filter = QFileDialog.getOpenFileName(self, _("Load rates"), "", "CSV (*.csv)")
        if filename:
            try:
                rates = read_rates(Path(filename))
                RateBook(rates, self.rules)
            except (OSError, ValueError, InvalidOperation, csv.Error) as exc:
                QMessageBox.warning(self, _("Historical currency projection"), str(exc))
                return
            self.rates = rates
            self.refresh()

    def load_rules(self):
        filename, _filter = QFileDialog.getOpenFileName(self, _("Load unit rules"), "", "CSV (*.csv)")
        if filename:
            try:
                rules = read_rules(Path(filename))
                RateBook(self.rates, rules)
            except (OSError, ValueError, InvalidOperation, csv.Error) as exc:
                QMessageBox.warning(self, _("Historical currency projection"), str(exc))
                return
            self.rules = rules
            self.refresh()

    def refresh(self):
        target = self.target.currentText()
        result = project_totals(RateBook(self.rates, self.rules), self.amounts, target)
        amount = result.rounded()
        value = str(amount) if amount is not None else "—"
        self.summary.setText(
            f"{value} {target} · {result.covered}/{result.count} · " + _("Unknown or undated") + f": {self.excluded}"
        )
        rows = [
            (day.isoformat(), target, "", ", ".join(sorted(sources)) or _("Native"))
            for day, sources in sorted(result.sources.items())
        ]
        rows.extend(
            (day.isoformat(), f"{site} {unit}".strip(), str(amount), reason)
            for (site, unit, day, reason), amount in sorted(result.unconverted.items())
        )
        self.table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
