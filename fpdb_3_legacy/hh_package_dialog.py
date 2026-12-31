"""Choose whole validated hands for a private handoff (#1631)."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hh_batch.contracts import COLLECTION_CODES, FileState, PreviewResult, Profile, Selection
from fpdb_3_legacy.i18n import gettext as _


def hand_range(text: str, count: int) -> tuple[int, ...]:
    """Parse local hand ordinals such as 1-3,5 without accepting duplicates."""
    result: set[int] = set()
    for part in text.split(","):
        match = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", part)
        if not match:
            raise ValueError
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= count:
            raise ValueError
        values = set(range(first, last + 1))
        if result & values:
            raise ValueError
        result.update(values)
    return tuple(sorted(result))


class PackageSelectionDialog(QDialog):
    """Review file and hand selections before choosing a private ZIP destination."""

    def __init__(self, preview: PreviewResult, parent: QWidget | None = None) -> None:  # noqa: PLR0915
        super().__init__(parent)
        self._profile = preview.options.profile
        self.setWindowTitle(_("Select hands for private review"))
        self.resize(650, 400)
        self._files = [file for file in preview.report.files if file.state is FileState.VALIDATED]
        self.table = QTableWidget(len(self._files), 3)
        self.table.setHorizontalHeaderLabels([_("Validated file"), _("Hand numbers"), _("Case code")])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAccessibleName(_("Package selection"))
        self._codes: list[QComboBox] = []
        for row, file in enumerate(self._files):
            item = QTableWidgetItem(file.output_name)
            item.setFlags((item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable)
            item.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(row, 0, item)
            self.table.setItem(row, 1, QTableWidgetItem(f"1-{file.hands}" if file.hands > 1 else "1"))
            code = QComboBox()
            code.addItem("")
            code.addItems(COLLECTION_CODES)
            self.table.setCellWidget(row, 2, code)
            self._codes.append(code)
        instructions = QLabel(
            _(
                "Select files and whole hand numbers, for example 1-3,5. M02 requires two to five consecutive hands across a game change."
            )
        )
        instructions.setWordWrap(True)
        risk = QLabel(_("Cards, stakes and distinctive play may still identify a hand. Keep the package private."))
        risk.setWordWrap(True)
        self.offer = QCheckBox(_("Prepare a short offer with case, PokerStars and tournament for manual review"))
        self.approve = QCheckBox(_("I reviewed this selection and the remaining privacy risks"))
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMaximumHeight(95)
        self.summary.setAccessibleName(_("Final package files"))
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.confirm = self.buttons.addButton(_("Choose ZIP destination…"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.confirm.setEnabled(False)
        self.approve.toggled.connect(self.confirm.setEnabled)
        self.offer.toggled.connect(self._changed)
        self.table.itemChanged.connect(self._changed)
        for code in self._codes:
            code.currentIndexChanged.connect(self._changed)
        self.buttons.accepted.connect(self._accept_selection)
        self.buttons.rejected.connect(self.reject)
        self._selections: tuple[Selection, ...] = ()
        layout = QVBoxLayout(self)
        layout.addWidget(instructions)
        layout.addWidget(self.table)
        layout.addWidget(self.summary)
        layout.addWidget(risk)
        layout.addWidget(self.offer)
        layout.addWidget(self.approve)
        layout.addWidget(self.error)
        layout.addWidget(self.buttons)
        self._changed()

    def _current_selection(self) -> tuple[Selection, ...]:
        selected = []
        for row, file in enumerate(self._files):
            if self.table.item(row, 0).checkState() != Qt.CheckState.Checked:
                continue
            hands = hand_range(self.table.item(row, 1).text(), file.hands)
            selected.append(
                Selection(file.ordinal, None if len(hands) == file.hands else hands, self._codes[row].currentText())
            )
        if not selected or (self.offer.isChecked() and any(not item.code for item in selected)):
            raise ValueError
        return tuple(selected)

    def _changed(self, *_args) -> None:
        self.approve.setChecked(False)
        try:
            selected = self._current_selection()
        except ValueError:
            self.summary.clear()
            self.approve.setEnabled(False)
            return
        self.approve.setEnabled(True)
        counts = {file.ordinal: file.hands for file in self._files}
        self.summary.setPlainText(
            "\n".join(
                _("history-%04d.txt — %d hands")
                % (index, counts[item.file_ordinal] if item.hand_ordinals is None else len(item.hand_ordinals))
                for index, item in enumerate(selected, 1)
            )
            + "\nprivacy-report.json"
        )

    def _accept_selection(self) -> None:
        if self._profile is not Profile.CONTRIBUTOR or not self.approve.isChecked():
            return
        try:
            selected = self._current_selection()
        except ValueError:
            self.error.setText(_("Choose valid hand numbers and a case code for each requested offer."))
            self.approve.setChecked(False)
            return
        self._selections = tuple(selected)
        self.accept()

    def selections(self) -> tuple[Selection, ...]:
        return self._selections

    def descriptors(self) -> dict[str, str] | None:
        return {"room": "PokerStars", "format": "tournament"} if self.offer.isChecked() else None
