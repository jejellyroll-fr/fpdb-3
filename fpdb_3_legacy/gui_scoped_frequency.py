# pylint: disable=invalid-name
"""Read-only view of a verified, scoped preflop frequency comparison."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.research_scoped_frequency import ScopedFrequency


def _rate(value: Decimal | None) -> str:
    return "Unavailable" if value is None else f"{value * 100:.1f}%"


class GuiScopedFrequency(QDialog):
    """Keep the original study alive while inspecting exact source decisions."""

    replay_requested = Signal(object)

    def __init__(self, result: ScopedFrequency, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.frequency = result
        self.setWindowTitle("Matched preflop frequencies")
        self.resize(820, 520)
        layout = QVBoxLayout(self)
        comparison = result.comparison
        field = result.field
        title = QLabel(f"{result.scope.spot} · {result.target}")
        title.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(title)
        field_text = ("Field: unavailable" if field is None else
                      f"Field (excluding Hero): {field.count}/{field.opportunities} · {_rate(field.rate)}")
        self.summary = QLabel(
            f"Hero, all eligible: {comparison.observed_count}/{len(comparison.rows)} · {_rate(comparison.observed_rate)}\n"
            f"{field_text}\n"
            f"Hero, exact matches: {comparison.matched_observed_count}/{comparison.matched_count} · "
            f"{_rate(comparison.matched_rate)}\n"
            f"Expected on those matches: {comparison.expected_count}/{comparison.matched_count} · "
            f"{_rate(comparison.expected_rate)}\n"
            f"Matched difference: {self._delta(comparison.delta)} · Coverage: {_rate(comparison.coverage)}"
        )
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        exclusions = ", ".join(f"{reason}: {count}" for reason, count in sorted(comparison.exclusions.items()))
        note = QLabel(
            "Only exact matches contribute to the strategy difference. The matched subset may be selective. "
            "Field observations do not imply a hidden-hand strategy."
            + (" Low coverage." if comparison.coverage is not None and comparison.coverage < Decimal("0.5") else "")
            + (f" Excluded: {exclusions}." if exclusions else "")
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(len(comparison.rows), 5, self)
        self.table.setHorizontalHeaderLabels(["Hand", "Action index", "Observed", "Expected", "Match"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        for index, row in enumerate(comparison.rows):
            ctx = row.observed.context
            values: tuple[Any, ...] = (ctx.hand_id, ctx.action_index, row.observed.action.kind,
                                       _rate(row.probability), row.reason or "Exact")
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(str(value)))
        self.table.resizeColumnsToContents()
        self.table.cellDoubleClicked.connect(self._replay)
        layout.addWidget(self.table)
        back = QPushButton("Back to original study")
        back.clicked.connect(self.reject)
        layout.addWidget(back)

    @staticmethod
    def _delta(value: Decimal | None) -> str:
        return "Unavailable" if value is None else f"{value * 100:+.1f} percentage points"

    def _replay(self, row: int, _column: int) -> None:
        if 0 <= row < len(self.frequency.comparison.rows):
            # The receiver must verify the source identity before seeking.
            self.replay_requested.emit(self.frequency.comparison.rows[row].observed.context)
