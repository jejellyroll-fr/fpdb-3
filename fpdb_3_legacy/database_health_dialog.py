"""Read-only SQLite health checks in the main window (#969)."""

from __future__ import annotations

import json
import logging
import threading
import traceback
import uuid
from dataclasses import dataclass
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

log = logging.getLogger(__name__)


@dataclass(slots=True)
class _HealthControls:
    status: QLabel
    progress: QProgressBar
    details: QPlainTextEdit
    quick_button: QPushButton
    full_button: QPushButton
    export_button: QPushButton
    close_button: QPushButton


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
            report = diagnose(
                self.database_path,
                quick=self.quick,
                cancelled=self.cancel_event,
                consistent_snapshot=True,
            )
        except DiagnosisCancelled:
            self.cancelled.emit()
        except Exception as error:  # noqa: BLE001 - contain worker failures at the UI boundary
            reference = uuid.uuid4().hex[:8]
            stack = "".join(traceback.format_tb(error.__traceback__))
            log.error(
                "Database health check failed (reference=%s, type=%s)\n%s",
                reference,
                type(error).__name__,
                stack,
            )
            self.failed.emit(_safe_failure_message(error, reference))
        else:
            self.completed.emit(report)

    def cancel(self) -> None:
        self.cancel_event.set()


def _safe_failure_message(error: Exception, reference: str) -> str:
    if isinstance(error, FileNotFoundError):
        return _("The database file is unavailable.")
    if isinstance(error, PermissionError):
        return _("Access to the database was denied.")
    if isinstance(error, OSError):
        return _("The database check could not access its working storage.")
    return _("The check failed. Diagnostic reference: {reference}").format(reference=reference)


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

        status = QLabel(_("Choose a quick check or a full integrity check."), self)
        status.setWordWrap(True)
        layout.addWidget(status)

        progress = QProgressBar(self)
        progress.setRange(0, 0)
        progress.hide()
        layout.addWidget(progress)

        details = QPlainTextEdit(self)
        details.setReadOnly(True)
        details.setPlaceholderText(_("The result will appear here."))
        details.setMinimumHeight(190)
        layout.addWidget(details)

        buttons = QHBoxLayout()
        quick_button = QPushButton(_("Quick check"), self)
        full_button = QPushButton(_("Full integrity check"), self)
        export_button = QPushButton(_("Export report…"), self)
        close_button = QPushButton(_("Close"), self)
        export_button.setEnabled(False)
        self._controls = _HealthControls(
            status,
            progress,
            details,
            quick_button,
            full_button,
            export_button,
            close_button,
        )
        for button in (quick_button, full_button, export_button, close_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        quick_button.clicked.connect(lambda: self.start_check(quick=True))
        full_button.clicked.connect(lambda: self.start_check(quick=False))
        export_button.clicked.connect(self.export_report)
        close_button.clicked.connect(self.reject)

    def start_check(self, *, quick: bool) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._report = None
        self._controls.export_button.setEnabled(False)
        self._controls.details.clear()
        self._controls.status.setText(_("Checking a working copy… You can cancel safely."))
        self._controls.progress.show()
        self._controls.quick_button.setEnabled(False)
        self._controls.full_button.setEnabled(False)
        self._controls.close_button.setText(_("Cancel"))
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
        self._controls.status.setText(f"{state}  {scope_label} {scope}")
        self._controls.details.setPlainText(json.dumps(report, indent=2, ensure_ascii=False, default=str))
        self._controls.export_button.setEnabled(True)

    def _failed(self, error_type: str) -> None:
        self._report = None
        self._controls.status.setText(_("The check failed. The database was not changed."))
        self._controls.details.setPlainText(error_type)

    def _cancelled(self) -> None:
        self._report = None
        self._controls.status.setText(_("The check was cancelled. The database was not changed."))
        self._controls.details.clear()

    def _worker_finished(self) -> None:
        self._controls.progress.hide()
        self._controls.quick_button.setEnabled(True)
        self._controls.full_button.setEnabled(True)
        self._controls.close_button.setText(_("Close"))
        self._controls.close_button.setEnabled(True)
        self._worker = None

    def reject(self) -> None:
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            self._controls.status.setText(_("Cancelling the check…"))
            self._controls.close_button.setEnabled(False)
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
        self._controls.status.setText(_("Report exported."))

    # Qt calls this virtual with camelCase; keep the framework's required name.
    # pylint: disable=invalid-name
    def closeEvent(self, event: QCloseEvent) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._controls.close_button.setEnabled(False)
            self._controls.status.setText(_("Cancelling the check before closing…"))
            event.ignore()
            return
        event.accept()
