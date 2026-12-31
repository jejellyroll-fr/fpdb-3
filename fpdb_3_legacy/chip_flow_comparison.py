"""Comparison dialog with separate, exact hand lists for each period."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QVBoxLayout

from .i18n import gettext as _


class FlowComparisonDialog(QDialog):
    def __init__(self, comparison, cohorts, format_amount, open_hand, parent=None):
        super().__init__(parent)
        self.setWindowTitle(_("Compare periods"))
        layout = QVBoxLayout(self)
        columns = QHBoxLayout()
        layout.addLayout(columns)
        for label, period, cohort in zip((_("Period A"), _("Period B")),
                                         (comparison.a, comparison.b), cohorts, strict=True):
            column = QVBoxLayout()
            columns.addLayout(column)
            amount = format_amount(period.amount) if period.amount is not None else _("Absent")
            text = _("{period} · {dates} · {amount} · {hands} hands · {excluded} excluded · cap {cap}").format(
                period=label, dates=" – ".join(cohort.dates), amount=amount, hands=len(period.hand_ids),
                excluded=period.excluded, cap=period.cap)
            if period.truncated:
                text += " · " + _("Truncated")
            text += " · " + _("Stake scope {scope}").format(scope=cohort.filters.get("stake_bb", _("All stakes")))
            heading = QLabel(text)
            heading.setTextFormat(Qt.TextFormat.PlainText)
            heading.setWordWrap(True)
            column.addWidget(heading)
            hands = QListWidget()
            for hand in period.hand_ids:
                hands.addItem(str(hand))
            hands.itemActivated.connect(lambda item: open_hand(int(item.data(Qt.ItemDataRole.DisplayRole))))
            column.addWidget(hands)
        delta = format_amount(comparison.delta) if comparison.delta is not None else _("Absent")
        notes = [_("B − A · {delta}").format(delta=delta),
                 _("Overlapping hands {count}").format(count=len(comparison.overlap))]
        if comparison.unequal_coverage:
            notes.append(_("Unequal coverage"))
        layout.addWidget(QLabel(" · ".join(notes)))
