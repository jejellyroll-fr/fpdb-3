"""Read-only SQLite health checks in the main window (#969)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.db_health import DiagnosisCancelled, diagnose
from fpdb_3_legacy.i18n import gettext as _


class _DiagnosisWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, database_path: str, *, quick: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.database_path = database_path
        self.quick = quick
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            report = diagnose(self.database_path, quick=self.quick, cancelled=self.cancel_event)
        except DiagnosisCancelled:
            self.cancelled.emit()
        except Exception as error:  # noqa: BLE001 - contain worker failures at the UI boundary
            self.failed.emit(type(error).__name__)
        else:
            self.completed.emit(report)

    def cancel(self) -> None:
        self.cancel_event.set()


class DatabaseHealthDialog(QDialog):
    """Run SQLite checks off the GUI thread and export the privacy-safe report."""

    def __init__(self, database_path: str | Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.database_path = str(database_path)
        self._worker: _DiagnosisWorker | None = None
        self._report: dict[str, Any] | None = None
        self.setWindowTitle(_("Database health"))
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        intro = QLabel(
            _("Check the current SQLite database. The check runs on a working copy and does not change it."),
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.status = QLabel(_("Choose a quick check or a full integrity check."), self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        self.details.setPlaceholderText(_("The result will appear here."))
        self.details.setMinimumHeight(190)
        layout.addWidget(self.details)

        buttons = QHBoxLayout()
        self.quick_button = QPushButton(_("Quick check"), self)
        self.full_button = QPushButton(_("Full integrity check"), self)
        self.export_button = QPushButton(_("Export report…"), self)
        self.close_button = QPushButton(_("Close"), self)
        self.export_button.setEnabled(False)
        for button in (self.quick_button, self.full_button, self.export_button, self.close_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.quick_button.clicked.connect(lambda: self.start_check(quick=True))
        self.full_button.clicked.connect(lambda: self.start_check(quick=False))
        self.export_button.clicked.connect(self.export_report)
        self.close_button.clicked.connect(self.reject)

    def start_check(self, *, quick: bool) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._report = None
        self.export_button.setEnabled(False)
        self.details.clear()
        self.status.setText(_("Checking a working copy… You can cancel safely."))
        self.progress.show()
        self.quick_button.setEnabled(False)
        self.full_button.setEnabled(False)
        self.close_button.setText(_("Cancel"))
        worker = _DiagnosisWorker(self.database_path, quick=quick, parent=self)
        self._worker = worker
        worker.completed.connect(self._finished)
        worker.failed.connect(self._failed)
        worker.cancelled.connect(self._cancelled)
        worker.finished.connect(self._worker_finished)
        worker.start()

    def _finished(self, report: object) -> None:
        if not isinstance(report, dict):
            self._failed("UnexpectedResult")
            return
        self._report = report
        integrity = report.get("integrity", {})
        scope = integrity.get("scope", "unknown") if isinstance(integrity, dict) else "unknown"
        state = _("Checks passed.") if integrity.get("ok") else _("Checks found a problem.")
        scope_label = _("Scope:")
        self.status.setText(f"{state}  {scope_label} {scope}")
        self.details.setPlainText(json.dumps(report, indent=2, ensure_ascii=False, default=str))
        self.export_button.setEnabled(True)

    def _failed(self, error_type: str) -> None:
        self._report = None
        self.status.setText(_("The check failed. The database was not changed."))
        self.details.setPlainText(_("Failure type: {kind}").format(kind=error_type))

    def _cancelled(self) -> None:
        self._report = None
        self.status.setText(_("The check was cancelled. The database was not changed."))
        self.details.clear()

    def _worker_finished(self) -> None:
        self.progress.hide()
        self.quick_button.setEnabled(True)
        self.full_button.setEnabled(True)
        self.close_button.setText(_("Close"))
        self.close_button.setEnabled(True)
        self._worker = None

    def reject(self) -> None:
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            self.status.setText(_("Cancelling the check…"))
            self.close_button.setEnabled(False)
            return
        super().reject()

    def export_report(self) -> None:
        if self._report is None:
            return
        filename, _selected_filter = QFileDialog.getSaveFileName(
            self,
            _("Export database health report"),
            "fpdb-database-health.json",
            _("JSON files (*.json)"),
        )
        if not filename:
            return
        try:
            Path(filename).write_text(json.dumps(self._report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, _("Report export failed"), _("Could not write the report: {kind}").format(kind=type(error).__name__))
            return
        self.status.setText(_("Report exported."))

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self.close_button.setEnabled(False)
            self.status.setText(_("Cancelling the check before closing…"))
            event.ignore()
            return
        event.accept()

