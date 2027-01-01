"""Offline, disposable learning previews. Samples cannot be exported (#1683)."""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, FileState, PreviewResult
from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob
from fpdb_3_legacy.hh_samples import SAMPLES
from fpdb_3_legacy.i18n import gettext as _


class SampleDialog(QDialog):
    """Run samples through the normal worker without changing the real batch."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Try a hand-history sample"))
        self.resize(620, 440)
        self._generation = 0
        self._local: Path | None = None
        self._jobs: dict[QtBatchJob, tuple[int, tempfile.TemporaryDirectory | None]] = {}
        self._closing = False
        self._started = False
        self.examples = QComboBox()
        self.examples.setAccessibleName(_("Sample"))
        for sample in SAMPLES:
            self.examples.addItem(_(sample.label))
        self.load = QPushButton(_("Load sample TXT…"))
        self.reset = QPushButton(_("Reset sample"))
        self.help = QLabel(
            _("Samples use a separate local preview. Reset clears the local sample and leaves your batch unchanged.")
        )
        self.help.setWordWrap(True)
        self.status = QLabel(_("Synthetic examples are for learning only."))
        self.status.setWordWrap(True)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName(_("Masked sample preview"))
        self.close_button = QPushButton(_("Close"))
        controls = QHBoxLayout()
        controls.addWidget(self.examples)
        controls.addWidget(self.load)
        controls.addWidget(self.reset)
        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self.help)
        layout.addWidget(self.status)
        layout.addWidget(self.preview)
        layout.addWidget(self.close_button)
        self.examples.currentIndexChanged.connect(self._example_changed)
        self.load.clicked.connect(self._load)
        self.reset.clicked.connect(self._reset)
        self.close_button.clicked.connect(self.close)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._started:
            self._started = True
            QTimer.singleShot(0, self._start)

    def _invalidate(self) -> None:
        self._generation += 1
        self.preview.clear()
        for job in self._jobs:
            job.cancel()

    def _example_changed(self, *_args) -> None:
        if self.examples.currentIndex() < len(SAMPLES):
            self._local = None
            self.examples.blockSignals(True)
            while self.examples.count() > len(SAMPLES):
                self.examples.removeItem(len(SAMPLES))
            self.examples.blockSignals(False)
        self._start()

    def _load(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(self, _("Choose one local sample"), "", _("Text files (*.txt)"))
        if not path:
            return
        self._local = Path(path)
        self.examples.blockSignals(True)
        if self.examples.count() == len(SAMPLES):
            self.examples.addItem(_("Local sample"))
        self.examples.setCurrentIndex(len(SAMPLES))
        self.examples.blockSignals(False)
        self._start()

    def _reset(self) -> None:
        self._local = None
        self.examples.blockSignals(True)
        while self.examples.count() > len(SAMPLES):
            self.examples.removeItem(len(SAMPLES))
        self.examples.setCurrentIndex(0)
        self.examples.blockSignals(False)
        self._start()

    def _start(self) -> None:
        if self._closing:
            return
        self._invalidate()
        temporary = None
        try:
            if self._local is None:
                temporary = tempfile.TemporaryDirectory(prefix="fpdb-sample-")
                path = Path(temporary.name) / "sample.txt"
                path.write_text(SAMPLES[self.examples.currentIndex()].text, encoding="utf-8")
            else:
                path = self._local
            job = QtBatchJob.start_preview([path], BatchOptions(), parent=self)
        except (BatchError, OSError):
            if temporary is not None:
                temporary.cleanup()
            self.status.setText(_("The sample could not be opened. Choose a readable TXT file or reset."))
            return
        self._jobs[job] = (self._generation, temporary)
        job.finished.connect(lambda: self._settle(job))
        job.failed.connect(lambda _code: self._settle(job))
        self.status.setText(_("Validating sample locally…"))

    def _show_result(self, result: PreviewResult) -> None:
        if not result.report.ready:
            codes = {f.code for f in result.report.findings}
            codes.update(f.code for item in result.report.files for f in item.findings)
            if "identity.ambiguous_hero" in codes:
                self.status.setText(
                    _(
                        "Sample blocked. Multiple private deals make Hero ambiguous. Choose the original history with one account."
                    )
                )
            else:
                self.status.setText(
                    _("Sample unverified. Check the source format and identity evidence.")
                    + (" " + ", ".join(sorted(codes)) if codes else "")
                )
            return
        file = next(item for item in result.report.files if item.state is FileState.VALIDATED)
        if result.staging_dir is None:
            raise BatchError("save.staging_invalid")
        with (result.staging_dir / "out" / file.output_name).open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        self.preview.setPlainText(data[: 256 * 1024].decode("utf-8", errors="replace"))
        self.status.setText(
            _("Validated masked sample. Preview is limited to the first 256 KiB.")
            if len(data) > 256 * 1024
            else _("Validated masked sample. Learning preview only.")
        )

    def _settle(self, job: QtBatchJob) -> None:
        state = self._jobs.pop(job, None)
        if state is None:
            return
        generation, temporary = state
        try:
            if generation == self._generation and not self._closing:
                result = job.result()
                if not isinstance(result, PreviewResult):
                    raise BatchError("worker.bad_result")
                self._show_result(result)
        except (BatchError, OSError, StopIteration):
            if generation == self._generation and not self._closing:
                self.status.setText(_("The sample could not be validated. Choose another TXT file or reset."))
        finally:
            job.finished.disconnect()
            job.failed.disconnect()
            job.discard()
            # Defer destruction until the current Qt signal handler returns.
            job.deleteLater()
            if temporary is not None:
                temporary.cleanup()
        if self._closing and not self._jobs:
            self.close()

    def reject(self) -> None:
        self.close()

    def closeEvent(self, event) -> None:
        self._closing = True
        self._local = None
        self._invalidate()
        if self._jobs:
            event.ignore()
        else:
            event.accept()
