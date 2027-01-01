"""Explicit local review and export of observed preflop opportunities."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .i18n import gettext as _
from .research_preflop_opportunities import (
    OpportunitiesExport,
    OpportunityExportConfig,
    build_opportunities_export,
)


def export_filters(filters: Mapping[str, Any]) -> dict[str, Any]:
    """Constrain the applied population to the supported PLO4 cash scope."""
    result = dict(filters)
    for key, expected in (("game", "omahahi"), ("limit", "pl")):
        value = result.get(key)
        values = value if isinstance(value, (list, tuple, set, frozenset)) else (value,)
        if value is not None and expected not in values:
            raise ValueError(_("Preflop export requires PLO4 pot-limit filters."))
        result[key] = [expected]
    if result.get("tournament") not in (None, False) or "tournament_id" in result:
        raise ValueError(_("Preflop export requires cash hands."))
    if result.get("hero") is False:
        raise ValueError(_("Preflop export requires the hero's decisions."))
    result["tournament"] = False
    result["hero"] = True
    return result


@dataclass
class _ExportDependencies:
    db: Any
    filters: dict[str, Any]
    factory: Callable[..., Any]
    retire: Callable[[Any], None]


@dataclass
class _ExportState:
    dependencies: _ExportDependencies
    worker: Any = None
    cancel: Event = field(default_factory=Event)
    serial: int = 0
    result: OpportunitiesExport | None = None


class PreflopExportDialog(QDialog):
    """Build a local preview on a worker and write only after explicit approval."""

    def __init__(self, parent: Any, db: Any, filters: Mapping[str, Any], worker_factory: Callable[..., Any],
                 retire_worker: Callable[[Any], None]) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(_("Export preflop opportunities"))
        self.resize(650, 480)
        dependencies = _ExportDependencies(db, export_filters(filters), worker_factory, retire_worker)
        self._state = _ExportState(dependencies)

        layout = QVBoxLayout(self)
        intro = QLabel(_("Post-session export of all eligible decisions in the current filters. "
                         "The scope is PLO4 pot-limit cash, six-max. No live HUD or upload is used."))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        hero_note = QLabel(_("Uses the hero stored in each hand. All eligible decisions are exported. "
                             "The default export includes hero cards and local hand IDs."))
        hero_note.setWordWrap(True)
        layout.addWidget(hero_note)
        self.preview_button = QPushButton(_("Build preview"))
        self.cancel_button = QPushButton(_("Cancel preview"))
        self.save_button = QPushButton(_("Save reviewed export…"))
        self.close_button = QPushButton(_("Close"))
        for button in (self.preview_button, self.cancel_button):
            layout.addWidget(button)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setAccessibleName(_("Export preview"))
        layout.addWidget(self.summary, 1)
        layout.addWidget(self.save_button)
        layout.addWidget(self.close_button)
        self.preview_button.clicked.connect(self._start)
        self.cancel_button.clicked.connect(self._cancel_preview)
        self.save_button.clicked.connect(self._save)
        self.close_button.clicked.connect(self.reject)
        self._invalidate()

    def _invalidate(self, *_args: Any) -> None:
        self._state.result = None
        self.summary.setPlainText(_("Build a preview to review counts, disclosures and limitations."))
        self._controls()

    def _controls(self) -> None:
        busy = self._state.worker is not None
        self.preview_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        self.save_button.setEnabled(not busy and self._state.result is not None)

    def _start(self) -> None:
        if self._state.worker is not None:
            return
        self._invalidate()
        self._state.serial += 1
        self._state.cancel = Event()
        cancelled = self._state.cancel
        filters = dict(self._state.dependencies.filters)
        config = OpportunityExportConfig()
        worker = self._state.dependencies.factory(
            self._state.dependencies.db, lambda db: build_opportunities_export(db, filters, config=config,
                                                            cancelled=cancelled.is_set),
            self._state.serial, self.parent(),
        )
        self._state.worker = worker
        worker.finished_ok.connect(self._done)
        worker.failed.connect(self._failed)
        worker.finished.connect(worker.deleteLater)
        self.summary.setPlainText(_("Building preview…"))
        self._controls()
        worker.start()

    def _release(self) -> None:
        if self._state.worker is not None:
            self._state.dependencies.retire(self._state.worker)
            self._state.worker = None

    def _cancel_preview(self) -> None:
        self._state.cancel.set()
        self._state.serial += 1
        self._release()
        self._invalidate()
        self.summary.setPlainText(_("Preview cancelled. Nothing was written."))

    def _done(self, result: OpportunitiesExport, serial: int) -> None:
        if serial != self._state.serial:
            return
        self._release()
        self._state.result = result
        preview = result.preview()
        counts = preview["coverage"]
        heading = _("Eligible hands: {hands} · Eligible decisions: {decisions} · Exported: {exported} · "
                    "Unavailable hands: {unavailable}").format(
            hands=counts.get("eligible_hands", 0), decisions=counts.get("eligible_decisions", 0),
            exported=counts.get("exported_decisions", 0), unavailable=counts.get("unavailable", 0),
        )
        self.summary.setPlainText(heading + "\n" + _("Selection, exclusions and disclosures") + "\n"
                                  + json.dumps(preview, indent=2, ensure_ascii=False, default=str))
        self._controls()

    def _failed(self, message: str, serial: int) -> None:
        if serial == self._state.serial:
            self._release()
            self._state.result = None
            self.summary.setPlainText(message)
            self._controls()

    def _save(self) -> None:
        result = self._state.result
        if result is None or self._state.worker is not None:
            return
        parent = QFileDialog.getExistingDirectory(self, _("Choose the parent folder"))
        if not parent:
            return
        name, ok = QInputDialog.getText(self, _("New export folder"), _("Folder name"), text="preflop-opportunities")
        if not ok:
            return
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,79}", name) or name.endswith((".", " ")):
            self.summary.appendPlainText(_("Choose a simple new folder name."))
            return
        try:
            result.write_new(Path(parent) / name)
        except OSError as exc:
            self.summary.appendPlainText(_("Export failed: {error}").format(error=exc))
            return
        self.summary.appendPlainText(_("Saved locally to {path}").format(path=Path(parent) / name))

    def done(self, result: int) -> None:
        self._state.cancel.set()
        self._state.serial += 1
        self._release()
        super().done(result)
