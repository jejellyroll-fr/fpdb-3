"""Explicit consent and cancellation for a selected source environment (#1472)."""

from __future__ import annotations

import os
import shlex
import subprocess  # nosec B404 - formats the displayed argument list only
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from fpdb_3_legacy.tiramisu import env_setup


class _Signals(QObject):
    progress = Signal(str)
    done = Signal(object)


class _SetupTask(QRunnable):
    def __init__(self, plan: env_setup.SetupPlan, cancel: Event) -> None:
        super().__init__()
        self.plan, self.cancel = plan, cancel
        self.signals = _Signals()

    def run(self) -> None:
        result: bool | Exception
        try:
            result = env_setup.execute_setup(self.plan, confirmed=True, cancelled=self.cancel.is_set,
                                             progress=self.signals.progress.emit)
        except Exception as exc:  # noqa: BLE001 - display errors in the dialog
            result = exc
        self.signals.done.emit(result)


class SetupDialog(QDialog):  # pylint: disable=too-many-instance-attributes
    """Review a plan before running any interpreter or package installer."""

    def __init__(self, plan: env_setup.SetupPlan, still_selected, parent=None) -> None:
        super().__init__(parent)
        self.plan, self.still_selected = plan, still_selected
        self.changed = False
        self._task: _SetupTask | None = None
        self._cancel = Event()
        self._closing = False
        self.setWindowTitle("Set up source environment")
        self.resize(600, 400)
        description = QLabel(
            f"Source {plan.root}\nEnvironment {plan.root / '.venv'}\n"
            f"Current state {plan.state}. Python {plan.python}. Required uv {plan.uv_version}."
        )
        description.setTextFormat(Qt.TextFormat.PlainText)
        description.setWordWrap(True)
        command = QPlainTextEdit()
        command.setReadOnly(True)
        format_command = subprocess.list2cmdline if os.name == "nt" else shlex.join
        command.setPlainText("\n\n".join(format_command(args) for args in env_setup.preview_commands(plan)))
        warning = QLabel(
            "The selected Python and uv will run. Locked packages may be downloaded and build hooks may execute "
            "source code. An existing environment is checked first and retained for rollback during repair. "
            "Global Python and FPDB profiles are not changed."
        )
        warning.setWordWrap(True)
        self.trust = QCheckBox("I trust this source and the selected tools.")
        self.start = QPushButton("Set up environment")
        self.start.setEnabled(False)
        self.trust.toggled.connect(self.start.setEnabled)
        self.start.clicked.connect(self._start)
        self.status = QLabel("No commands have been run.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        layout = QVBoxLayout(self)
        for widget in (description, command, warning, self.trust, self.status, self.start, self.close_button):
            layout.addWidget(widget)

    def _start(self) -> None:
        if self._task is not None or not self.trust.isChecked():
            return
        if not self.still_selected():
            self.status.setText("The selected installation changed. Review it again.")
            self.start.setEnabled(False)
            return
        self._cancel.clear()
        self._task = _SetupTask(self.plan, self._cancel)
        self._task.signals.progress.connect(self.status.setText, Qt.ConnectionType.QueuedConnection)
        self._task.signals.done.connect(self._done, Qt.ConnectionType.QueuedConnection)
        self.start.setEnabled(False)
        self.trust.setEnabled(False)
        self.close_button.setText("Cancel setup")
        QThreadPool.globalInstance().start(self._task)

    def _done(self, result) -> None:
        self._task = None
        self.close_button.setText("Close")
        if isinstance(result, Exception):
            self.status.setText(f"Setup did not complete. {result}")
            self.trust.setEnabled(True)
            self.start.setEnabled(self.trust.isChecked())
        else:
            self.changed = bool(result)
            self.status.setText("Environment verified." if result else "The existing environment is already synchronized.")
        if self._closing:
            super().reject()
        self._closing = False

    def reject(self) -> None:
        if self._task is not None:
            self._closing = True
            self._cancel.set()
            self.status.setText("Cancelling and restoring the previous environment…")
            return
        super().reject()
