"""Exercise the desktop batch adapter with real workers and synthetic hands."""

import json
import sys
import zipfile

import pytest
from PySide6.QtCore import QProcess
from PySide6.QtTest import QSignalSpy

from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, Selection
from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob
from tests.helpers.hh_synthetic import HAND_IDS, HOLDEM_HAND, PLAYERS, STUD_HI_HAND

pytestmark = pytest.mark.qt


def _finish(qtbot, job):
    qtbot.waitUntil(job.done, timeout=60_000)
    assert job._process.state() == QProcess.ProcessState.NotRunning
    return job.result()


def _close_all(jobs):
    """Release every worker even if an earlier close fails."""
    original_error = sys.exc_info()[0] is not None
    errors = []
    for job in reversed(jobs):
        try:
            job_dir = job._session.job.path
            job.close()
            if job_dir.exists():
                errors.append(AssertionError("Batch staging was not removed"))
        except BatchError as error:
            errors.append(error)
    if errors and not original_error:
        raise errors[0]


def test_real_desktop_preview_save_and_package(tmp_path, qtbot):
    sources = [tmp_path / "private-holdem.txt", tmp_path / "private-stud.txt"]
    for path, text in zip(sources, (HOLDEM_HAND, STUD_HI_HAND), strict=True):
        path.write_text(text, encoding="utf-8")
    original_bytes = [path.read_bytes() for path in sources]
    original_method = Hand.addPlayer
    jobs = []
    try:
        preview_job = QtBatchJob.start_preview(sources, BatchOptions())
        jobs.append(preview_job)
        finished, failed = QSignalSpy(preview_job.finished), QSignalSpy(preview_job.failed)
        preview = _finish(qtbot, preview_job)
        assert finished.count() == 1 and failed.count() == 0
        assert preview.report.ready
        assert len(preview.report.files) == 2
        assert Hand.addPlayer is original_method

        destination = tmp_path / "published"
        save = QtBatchJob.start_save(preview, destination)
        jobs.append(save)
        assert _finish(qtbot, save) == preview.report
        output = "".join(path.read_text(encoding="utf-8") for path in destination.iterdir())
        assert all(marker not in output for marker in (*PLAYERS, *HAND_IDS))

        package = QtBatchJob.start_package(preview, [Selection(1)], tmp_path / "review.zip")
        jobs.append(package)
        result = _finish(qtbot, package)
        with zipfile.ZipFile(result.path) as archive:
            assert archive.namelist() == list(result.entries)
            manifest = json.loads(archive.read("privacy-report.json"))
            assert manifest["selected_hands"] == 1
            assert manifest["files"][0]["file"] == "history-0001.txt"
            shared = "".join(archive.read(name).decode("utf-8") for name in archive.namelist())
            assert all(marker not in shared for marker in (*PLAYERS, *HAND_IDS, str(tmp_path)))
        assert [path.read_bytes() for path in sources] == original_bytes
        assert Hand.addPlayer is original_method
    finally:
        _close_all(jobs)


def test_real_desktop_rejects_changed_source_and_allows_fresh_preview(tmp_path, qtbot):
    source = tmp_path / "source.txt"
    source.write_text(HOLDEM_HAND, encoding="utf-8")
    destination = tmp_path / "published"
    jobs = []
    try:
        preview_job = QtBatchJob.start_preview([source], BatchOptions())
        jobs.append(preview_job)
        preview = _finish(qtbot, preview_job)
        assert preview.report.ready
        source.write_text(HOLDEM_HAND + "\n", encoding="utf-8")
        changed = source.read_bytes()
        save = QtBatchJob.start_save(preview, destination)
        jobs.append(save)
        failed = QSignalSpy(save.failed)
        with pytest.raises(BatchError, match="save.source_changed"):
            _finish(qtbot, save)
        assert failed.count() == 1
        assert not destination.exists()
        assert source.read_bytes() == changed

        retry = QtBatchJob.start_preview([source], BatchOptions())
        jobs.append(retry)
        fresh = _finish(qtbot, retry)
        assert fresh.report.ready
        publish = QtBatchJob.start_save(fresh, destination)
        jobs.append(publish)
        assert _finish(qtbot, publish) == fresh.report
        assert destination.is_dir()
        assert source.read_bytes() == changed
    finally:
        _close_all(jobs)
