"""In-flight snapshots and compatible private scope reuse."""

import json
import shutil
from datetime import timedelta

import pytest

from fpdb_3_legacy.hh_batch import client, engine, provisional
from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions
from tests.helpers.hh_synthetic import HOLDEM_HAND, STUD_HI_HAND, archived
from tests.test_hh_batch_qt import isolated_qt_jobs as _isolated_qt_jobs

isolated_qt_jobs = _isolated_qt_jobs


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "source.txt"
    path.write_text(archived(STUD_HI_HAND + "\n\n" + HOLDEM_HAND), encoding="utf-8")
    return path


def test_provisional_is_published_before_validation_and_matches_final(tmp_path, source):
    captured = []
    stage = tmp_path / "stage"

    def observe(progress):
        if progress.stage != "preview":
            return
        directory = stage / "provisional"
        ordinal = progress.file_ordinal
        assert provisional.count(directory, ordinal) == 2
        entry = provisional.entry(directory, ordinal, 2)
        assert entry and entry.start < entry.end
        data = (directory / f"{ordinal}.txt").read_bytes()
        captured.append(data[entry.start:entry.end])
        assert provisional.entry(directory, ordinal, 3) is None

    result = engine.build_preview([source], BatchOptions(time_shift=timedelta(days=-7)), stage, progress=observe)
    assert result.report.ready and captured
    entry = result.hands[1]
    output = (stage / "out" / result.report.files[0].output_name).read_bytes()
    assert captured == [output[entry.start:entry.end]]
    assert not (stage / "provisional").exists()


def test_cancel_removes_provisional_outputs(tmp_path, source):
    cancelled = False
    stage = tmp_path / "stage"

    def observe(progress):
        nonlocal cancelled
        cancelled |= progress.stage == "preview"

    result = engine.build_preview([source], BatchOptions(), stage, progress=observe, should_cancel=lambda: cancelled)
    assert result.report.cancelled and not result.report.ready
    assert not (stage / "provisional").exists()
    assert not list((stage / "out").iterdir())


def test_shift_reuses_scope_over_real_worker_and_rejects_changed_source(tmp_path, source):
    original = engine.build_preview([source], BatchOptions(time_shift=timedelta(days=-7)), tmp_path / "first")
    reuse = provisional.capture(original)
    assert reuse
    restored = provisional.from_json(json.loads(json.dumps(provisional.to_json(reuse))))
    with client.BatchJob(client.Session.preview([source], BatchOptions(time_shift=timedelta(days=-14)), reuse=restored)) as job:
        revised = job.result(60)
        assert revised.report.ready
        for kind in ("names", "hand", "tournament", "table"):
            assert revised.mapping[kind] == original.mapping[kind]
        assert revised.time_shift == timedelta(days=-14)
    source.write_text("changed", encoding="utf-8")
    with client.BatchJob(client.Session.preview([source], BatchOptions(), reuse=restored)) as job:
        with pytest.raises(BatchError) as error:
            job.result(60)
        assert error.value.code == "save.source_changed"


@pytest.mark.qt
def test_desktop_browses_provisional_without_approval_or_worker(qtbot, tmp_path, source):
    from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog

    directory = tmp_path / "snapshot"
    stage = tmp_path / "stage"

    def observe(progress):
        if progress.stage == "preview":
            shutil.copytree(stage / "provisional", directory)

    engine.build_preview([source], BatchOptions(), stage, progress=observe)
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)

    class Job:
        def provisional_directory(self):
            return directory

    job = Job()
    dialog._active, dialog._kind = job, "preview"
    dialog._add_provisional(job, 0)
    # The inventory may number from one, so use the index that was actually published.
    if not dialog._provisional_files:
        ordinal = int(next(directory.glob("*.idx")).stem)
        dialog._add_provisional(job, ordinal)
    assert dialog.hand.isEnabled()
    dialog.hand.setValue(2)
    assert dialog.masked.toPlainText().count("PokerStars Hand #") == 1
    assert "Provisional" in dialog.hand_hint.text()
    assert not dialog.approve.isEnabled() and not dialog.save.isEnabled()
    dialog._active = None
    dialog._invalidate()


@pytest.mark.qt
def test_desktop_coalesces_shift_edits_and_discards_old_revision(qtbot, tmp_path, source, monkeypatch):
    from PySide6.QtCore import QObject, Signal

    from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog

    preview = engine.build_preview([source], BatchOptions(), tmp_path / "stage")
    calls = []
    monkeypatch.setattr(HandHistoryBatchDialog, "_start_preview", lambda self: calls.append(self._reuse))
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.inputs.addItem(str(source))
    dialog._preview = preview

    class Job(QObject):
        progressed = Signal()
        finished = Signal()
        failed = Signal(str)

        def __init__(self):
            super().__init__()
            self.cancelled = self.closed = False

        def cancel(self):
            self.cancelled = True

        def close(self):
            self.closed = True

    dialog.custom_shift.setChecked(True)
    dialog.shift_weeks.setValue(8)
    dialog.shift_weeks.setValue(9)
    qtbot.waitUntil(lambda: len(calls) == 1, timeout=3000)
    assert calls[0] is not None

    old = Job()
    dialog._active_reuse = calls[0]
    dialog._watch(old, "preview")
    dialog._update_controls()
    dialog.shift_weeks.setValue(10)
    assert old.cancelled and dialog._active is None
    old.finished.emit()
    assert old.closed and not dialog._superseded
    dialog._refresh.stop()
    dialog._invalidate()


@pytest.mark.qt
def test_real_worker_exposes_snapshot_before_validation(qtbot, tmp_path, source, isolated_qt_jobs):
    from tests.test_hh_batch_qt import release, wait_done, wait_file

    job, gate = isolated_qt_jobs(source, "real-phase", "preview")
    try:
        assert wait_file(qtbot, gate, "phase") == "preview"
        directory = job.provisional_directory()
        ordinal = int(next(directory.glob("*.idx")).stem)
        entry = provisional.entry(directory, ordinal, 2)
        assert entry is not None
        snapshot = (directory / f"{ordinal}.txt").read_bytes()[entry.start:entry.end]
        assert not job.done()
    finally:
        release(gate)
    wait_done(qtbot, job)
    result = job.result()
    assert result.report.ready
    final = next(hand for hand in result.hands if hand.file_ordinal == ordinal and hand.hand_ordinal == 2)
    output = (result.staging_dir / "out" / result.report.files[0].output_name).read_bytes()
    assert snapshot == output[final.start:final.end]
