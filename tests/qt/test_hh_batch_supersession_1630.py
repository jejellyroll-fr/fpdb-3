"""Deterministic out-of-order desktop preview completion checks (#1630)."""

import pytest
from PySide6.QtCore import QObject, Signal

from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob
from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class PendingJob(QObject):
    progressed = Signal()
    finished = Signal()
    failed = Signal(str)

    def __init__(self, preview=None):
        super().__init__()
        self.cancelled = False
        self.closed = False
        self.preview = preview
        self.result_calls = 0
        self.poll_calls = 0

    def cancel(self):
        self.cancelled = True

    def close(self):
        self.closed = True

    def poll(self):
        self.poll_calls += 1
        return []

    def result(self):
        self.result_calls += 1
        return self.preview


def test_obsolete_previews_cannot_restore_approval_or_block_close(qtbot, tmp_path, monkeypatch):
    jobs = []

    def start(*_args, **_kwargs):
        job = PendingJob(valid_preview)
        jobs.append(job)
        return job

    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._add([str(source)])
    qtbot.waitUntil(lambda: dialog._preview is not None, timeout=30000)
    assert dialog._preview.report.ready
    valid_preview = dialog._preview
    dialog.approve.setChecked(True)
    monkeypatch.setattr(QtBatchJob, "start_preview", start)
    dialog.custom_shift.setChecked(True)
    assert not dialog.approve.isChecked()
    dialog._refresh.stop()
    dialog._start_preview()
    assert dialog._active is jobs[0]
    assert dialog.shift_weeks.isEnabled()

    for weeks in (2, 3):
        dialog.shift_weeks.setValue(weeks)
        assert jobs[-1].cancelled
        dialog._refresh.stop()
        dialog._start_preview()
    assert dialog._active is jobs[2]

    jobs[1].progressed.emit()
    jobs[1].finished.emit()
    jobs[0].failed.emit("worker.cancelled")
    assert jobs[0].closed and jobs[1].closed
    assert jobs[1].result_calls == jobs[1].poll_calls == 0
    assert dialog._active is jobs[2]
    assert dialog._preview is None and not dialog.approve.isEnabled()

    dialog.close()
    assert jobs[2].cancelled and dialog.isVisible()
    jobs[2].failed.emit("worker.cancelled")
    assert jobs[2].closed and not dialog.isVisible()


def test_close_waits_for_superseded_jobs(qtbot, tmp_path, monkeypatch):
    job = PendingJob()
    saves = []
    monkeypatch.setattr(QtBatchJob, "start_preview", lambda *_a, **_kw: job)
    monkeypatch.setattr(QtBatchJob, "start_save", lambda *a, **kw: saves.append((a, kw)))
    monkeypatch.setattr(QtBatchJob, "start_package", lambda *a, **kw: saves.append((a, kw)))
    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    destination = tmp_path / "chosen-output"
    dialog.destination.setText(str(destination))
    dialog._add([str(source)])
    dialog._refresh.stop()
    dialog._start_preview()
    dialog.shift_weeks.setValue(dialog.shift_weeks.value() + 1)
    dialog.close()
    assert dialog.isVisible() and job.cancelled
    job.failed.emit("worker.cancelled")
    assert job.closed and not dialog.isVisible()
    assert not saves and not destination.exists()
