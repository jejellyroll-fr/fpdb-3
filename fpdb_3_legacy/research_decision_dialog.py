"""Keyboard-accessible, paged view of a source-bound Research ledger."""

import weakref
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from shiboken6 import isValid

from .i18n import gettext as _
from .research_decision_explanations import DEFINITION_VERSION, VERSIONS, DecisionReference


def state_label(state: str) -> str:
    return {"eligible": _("Eligible"), "excluded": _("Excluded"), "unknown": _("Unknown"),
            "unsupported": _("Unsupported")}.get(state, _("Unavailable"))


def reason_label(reason: str) -> str:
    labels = {
        "no_responsive_opponent": _("No responsive opponent"),
        "raise_unavailable": _("Raise unavailable"),
        "fold_unavailable": _("Fold unavailable"),
        "unknown_raise_rights": _("Raise rights unknown"),
        "unknown_fold_rights": _("Fold rights unknown"),
        "unverified_source_action": _("Unverified source action"),
        "inconsistent_observed_action": _("Observed action conflicts with the rules"),
        "legal_four_bet_opportunity": _("Legal 4-bet opportunity"),
        "legal_fold_response": _("Legal fold response"),
        "unsupported_betting_structure": _("Unsupported betting structure"),
    }
    return labels.get(reason, reason.replace("_", " "))


class ResearchExplanationDialog(QDialog):  # pylint: disable=too-many-instance-attributes
    def __init__(self, browser: Any, handle: Any) -> None:
        super().__init__(browser)
        self.browser = browser
        self.handle = handle
        self.offset = 0
        self.rows: list[dict[str, Any]] = []
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(_("Research decision explanations"))
        self.resize(1050, 480)
        layout = QVBoxLayout(self)
        self.heading = QLabel(
            f"{VERSIONS[handle.metric]} · {handle.candidates} " + _("Decisions")
            + f" · {handle.hands} " + _("Hands") + f" · {handle.snapshot[:12]}"
        )
        self.heading.setWordWrap(True)
        self.heading.setText(self.heading.text() + f"\n{DEFINITION_VERSION} · {handle.filters}")
        layout.addWidget(self.heading)
        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels([
            _("Hand ID"), _("Player"), _("Action"), _("State"), _("Reason"),
        ])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._details)
        self.table.itemDoubleClicked.connect(lambda _item: self._open())
        layout.addWidget(self.table)
        self.details = QLabel()
        self.details.setWordWrap(True)
        layout.addWidget(self.details)
        self.status = QLabel()
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.previous = QPushButton(_("Previous page"))
        self.next = QPushButton(_("Next page"))
        self.open_button = QPushButton(_("Open in replayer"))
        self.previous.clicked.connect(lambda: self._page(max(0, self.offset - 100)))
        self.next.clicked.connect(lambda: self._page(self.offset + 100))
        self.open_button.clicked.connect(self._open)
        for button in (self.previous, self.next, self.open_button):
            controls.addWidget(button)
        controls.addStretch()
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.close)
        controls.addWidget(close)
        layout.addLayout(controls)
        self._page(0)

    def _page(self, offset: int) -> None:
        if self.handle._closed:
            self.status.setText(_("This study is stale. Run the query again."))
            return
        self.offset = offset
        self.rows = self.handle.page(offset, 100)
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            for col, value in enumerate((row["database_hand_id"], row["player"], row["observed"],
                                         state_label(row["state"]), reason_label(row["reason"]))):
                self.table.setItem(index, col, QTableWidgetItem(str(value) if value is not None else "—"))
        self.previous.setEnabled(offset > 0)
        self.next.setEnabled(offset + len(self.rows) < self.handle.candidates)
        self.open_button.setEnabled(False)
        self.details.setText("")
        self.status.setText(_("Select a decision to inspect its pre-action facts."))
        self.table.resizeColumnsToContents()
        if self.rows:
            self.table.selectRow(0)

    def _details(self) -> None:
        self.status.setText(_("Select a decision to inspect its pre-action facts."))
        index = self.table.currentRow()
        if not 0 <= index < len(self.rows):
            self.open_button.setEnabled(False)
            return
        row = self.rows[index]
        self.open_button.setEnabled(bool(row["reference"]) and not self.handle._closed)
        def value(key: str) -> str:
            item = row.get(key)
            return _("Unavailable") if item is None else str(item)
        reference = row.get("reference") or {}
        self.details.setText(
            f"{reference.get('room', '—')} · {reference.get('site_hand', '—')} · "
            + _("Source action") + f" #{row['action_no']} · " + _("Seat") + f" {reference.get('seat', '—')}\n"
            + _("Facing action") + f" #{value('facing_action')} · " + _("Facing seat") + f" {value('facing_seat')} · "
            + _("Live price") + f" {value('live_price')} · " + _("To call") + f" {value('to_call')} · "
            + _("Remaining stack") + f" {value('remaining_stack')}\n"
            + _("Responders") + f" {value('responders')} · " + _("Can fold") + f" {value('can_fold')} · "
            + _("Can raise") + f" {value('can_raise')} · " + _("Rule version") + f" {value('legality_version')}"
        )

    def _open(self) -> None:
        index = self.table.currentRow()
        if self.handle._closed or not 0 <= index < len(self.rows):
            self.status.setText(_("This study is stale. Run the query again."))
            return
        payload = self.rows[index]["reference"]
        if not payload:
            self.status.setText(_("Decision identity is unavailable."))
            return
        ref = DecisionReference(**payload)
        offset, scroll = self.offset, self.table.verticalScrollBar().value()
        dialog_ref = weakref.ref(self)

        def restore() -> None:
            dialog = dialog_ref()
            if dialog is None or not isValid(dialog) or dialog.handle._closed:
                return
            if dialog.offset != offset:
                dialog._page(offset)
            for row_index, row in enumerate(dialog.rows):
                if row.get("reference") == payload:
                    dialog.table.selectRow(row_index)
                    dialog.table.verticalScrollBar().setValue(scroll)
                    dialog.show()
                    dialog.raise_()
                    dialog.activateWindow()
                    dialog.table.setFocus()
                    return

        if not self.browser._open_in_replayer(
            [ref.database_hand_id], research_decision=ref, on_replay_closed=restore,
        ):
            self.status.setText(_("Decision identity is unavailable or changed. Run the query again."))
        else:
            self.status.setText(_("Select a decision to inspect its pre-action facts."))
