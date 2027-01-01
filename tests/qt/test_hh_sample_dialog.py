"""Sample requests are disposable and cannot change the real batch."""

from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QFileDialog

from fpdb_3_legacy.hh_batch.contracts import BatchReport, FileResult, FileState, PreviewResult, Profile
from fpdb_3_legacy.hh_sample_dialog import SampleDialog

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class DeferredJob(QObject):
    finished = Signal()
    failed = Signal(str)

    def __init__(self, result):
        super().__init__()
        self.value = result
        self.cancelled = False
        self.closed = False

    def cancel(self):
        self.cancelled = True

    def result(self):
        return self.value

    def discard(self):
        self.closed = True


def test_late_sample_cannot_reappear_after_reset(qtbot, tmp_path, monkeypatch):
    stage = tmp_path / "stage"
    (stage / "out").mkdir(parents=True)
    (stage / "out" / "history.txt").write_text("MASKED_CURRENT", encoding="utf-8")
    result = PreviewResult(
        BatchReport(Profile.CONTRIBUTOR, (FileResult(1, FileState.VALIDATED, "history.txt", 1),)),
        staging_dir=stage,
    )
    jobs = []

    def start(paths, options, parent):
        job = DeferredJob(result)
        jobs.append((job, Path(paths[0])))
        return job

    monkeypatch.setattr("fpdb_3_legacy.hh_sample_dialog.QtBatchJob.start_preview", start)
    dialog = SampleDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: len(jobs) == 1)
    local = tmp_path / "private.txt"
    local.write_text("PRIVATE_SAMPLE", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(local), ""))
    dialog._load()
    assert len(jobs) == 2 and jobs[0][0].cancelled
    dialog._reset()
    assert len(jobs) == 3 and jobs[1][0].cancelled
    assert dialog._local is None and dialog.examples.count() == 3
    jobs[1][0].finished.emit()
    jobs[0][0].finished.emit()
    assert not dialog.preview.toPlainText()
    jobs[2][0].finished.emit()
    assert dialog.preview.toPlainText() == "MASKED_CURRENT"
    assert all(job.closed for job, _ in jobs)
    assert not jobs[0][1].exists() and local.exists()


def test_real_sample_switch_and_reset(qtbot):
    dialog = SampleDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: "Validated" in dialog.status.text(), timeout=30000)
    dialog.examples.setCurrentIndex(1)
    qtbot.waitUntil(lambda: "Validated" in dialog.status.text(), timeout=30000)
    assert "Triple Draw 2-7 Lowball" in dialog.preview.toPlainText()
    dialog.examples.setCurrentIndex(2)
    qtbot.waitUntil(lambda: "blocked" in dialog.status.text(), timeout=30000)
    assert not dialog.preview.toPlainText()
    dialog.reset.click()
    qtbot.waitUntil(lambda: "Validated" in dialog.status.text(), timeout=30000)


def test_local_unreadable_sample_reset_and_close(qtbot, tmp_path, monkeypatch):
    dialog = SampleDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: "Validated" in dialog.status.text(), timeout=30000)
    missing = tmp_path / "PRIVATE_MISSING.txt"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(missing), ""))
    dialog._load()
    qtbot.waitUntil(lambda: not dialog._jobs, timeout=30000)
    assert not dialog.preview.toPlainText()
    assert "PRIVATE_MISSING" not in dialog.status.text()
    dialog._reset()
    dialog.close()
    qtbot.waitUntil(lambda: not dialog._jobs, timeout=30000)
    assert not dialog.isVisible()


def test_opening_sample_preserves_real_selection(qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog

    real = tmp_path / "real.txt"
    real.write_text("unchanged", encoding="utf-8")
    main = HandHistoryBatchDialog()
    qtbot.addWidget(main)
    main._add([str(real)])
    monkeypatch.setattr(SampleDialog, "exec", lambda _self: 0)
    main._try_sample()
    assert main.inputs.count() == 1
    assert main._input_path(main.inputs.item(0)) == str(real)
    assert real.read_text(encoding="utf-8") == "unchanged"


def test_modal_sample_closes(qtbot):
    from PySide6.QtCore import QTimer

    dialog = SampleDialog()
    qtbot.addWidget(dialog)
    QTimer.singleShot(100, dialog.close)
    dialog.exec()
    assert not dialog.isVisible()
    assert not dialog._jobs


def test_repeated_sample_resets_release_finished_qt_jobs(qtbot, tmp_path, monkeypatch):
    from shiboken6 import isValid

    stage = tmp_path / "stage"
    (stage / "out").mkdir(parents=True)
    (stage / "out" / "history.txt").write_text("MASKED", encoding="utf-8")
    result = PreviewResult(
        BatchReport(Profile.CONTRIBUTOR, (FileResult(1, FileState.VALIDATED, "history.txt", 1),)),
        staging_dir=stage,
    )
    jobs = []

    def start(paths, options, parent):
        job = DeferredJob(result)
        jobs.append(job)
        return job

    monkeypatch.setattr("fpdb_3_legacy.hh_sample_dialog.QtBatchJob.start_preview", start)
    dialog = SampleDialog()
    qtbot.addWidget(dialog)
    for _ in range(20):
        dialog._reset()
        jobs[-1].finished.emit()
    qtbot.waitUntil(lambda: all(not isValid(job) for job in jobs))
    assert not dialog._jobs and dialog.preview.toPlainText() == "MASKED"
