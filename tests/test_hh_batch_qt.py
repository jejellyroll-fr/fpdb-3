"""#1626 C01–C12 over actual Qt signals, QProcess and JSON Lines.

The fault modes use the scripted engine and packager in a real worker.
The held parser is real. Separate tests exercise the real business engine
when its independently owned modules are available in the checkout.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile

import pytest
from PySide6.QtCore import QProcess, QTimer
from PySide6.QtTest import QSignalSpy

from fpdb_3_legacy import anonymize_hh
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hh_batch import client, staging, worker
from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, PreviewResult
from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob
from fpdb_3_legacy.ImprovedErrorHandler import ImprovedErrorHandler, get_improved_error_handler
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.hh_isolation_double import MARKER
from tests.helpers.hh_synthetic import HOLDEM_HAND, PLAYERS, STUD_HI_HAND
from tests.helpers.parser_regression import file_snapshot
from tests.test_wave2_seat_observation import TEXT

pytestmark = pytest.mark.qt
TIMEOUT = 60_000
BUSINESS_MODULES = ("identity", "policies", "integrity", "package")
HAS_BUSINESS = all(importlib.util.find_spec(f"fpdb_3_legacy.hh_batch.{name}") for name in BUSINESS_MODULES)


@pytest.fixture
def isolated_qt_jobs(tmp_path, monkeypatch):
    """Own only these jobs; assertions check cleanup before fixture teardown."""
    temp, home = tmp_path / "systemp", tmp_path / "home"
    temp.mkdir()
    home.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    for key in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(key, str(temp))
    for key in ("HOME", "USERPROFILE", "FPDB_DATA_DIR"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.delenv("HH_DOUBLE", raising=False)
    monkeypatch.delenv("HH_DOUBLE_PACKAGE", raising=False)
    monkeypatch.setattr(client, "_worker_command", lambda: [sys.executable, "-m", "tests.helpers.hh_qt_worker"])
    jobs: list[QtBatchJob] = []

    def start(source, mode="double-hold", phase=None, options=None):
        folder = tmp_path / f"control-{len(jobs)}"
        folder.mkdir()
        monkeypatch.setenv("HH_BARRIER", str(folder))
        monkeypatch.setenv("HH_QT_MODE", mode)
        if phase:
            monkeypatch.setenv("HH_QT_PHASE", phase)
        paths = source if isinstance(source, (list, tuple)) else [source]
        job = QtBatchJob.start_preview(paths, options or BatchOptions())
        jobs.append(job)
        return job, folder

    yield start
    for job in jobs:
        job.close()


def source_file(tmp_path, name="source.txt", text=STUD_HI_HAND):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def wait_file(qtbot, folder, name):
    qtbot.waitUntil((folder / name).exists, timeout=TIMEOUT)
    return json.loads((folder / name).read_text(encoding="utf-8"))


def wait_done(qtbot, job):
    qtbot.waitUntil(job.done, timeout=TIMEOUT)
    assert job._process.state() == QProcess.ProcessState.NotRunning


def release(folder):
    (folder / "go").touch()


def import_hands(tmp_path, source):
    config_dir = tmp_path / "live-config"
    config_dir.mkdir(exist_ok=True)
    config = anonymize_hh._temp_config(config_dir)
    parser = PokerStars(config=config, in_path=str(source), autostart=True)
    return file_snapshot(parser.getProcessedHands())


def assert_clean(job):
    path = job._session.job.path
    job.close()
    assert job._process.state() == QProcess.ProcessState.NotRunning
    assert not path.exists()
    assert not staging.lock_path(path).exists()


def test_c01_live_import_while_worker_collects(tmp_path, qtbot, isolated_qt_jobs):
    original = Hand.addPlayer
    live = source_file(tmp_path, "live.txt", HOLDEM_HAND.replace("Alice", "OtherAlice"))
    source = source_file(tmp_path)
    before = import_hands(tmp_path, live)
    job, gate = isolated_qt_jobs(source)
    progress, finished, failed = QSignalSpy(job.progressed), QSignalSpy(job.finished), QSignalSpy(job.failed)
    info = wait_file(qtbot, gate, "worker")
    assert wait_file(qtbot, gate, "collecting") is True
    assert info["pid"] == job._process.processId() != os.getpid()
    assert info["data"] == str(job._session.job.data)
    assert Hand.addPlayer is original
    assert import_hands(tmp_path, live) == before
    release(gate)
    wait_done(qtbot, job)
    assert finished.count() == 1 and failed.count() == 0
    assert progress.count() >= 1
    assert job.result().report.ready
    assert set(wait_file(qtbot, gate, "seated")) == set(PLAYERS)
    assert wait_file(qtbot, gate, "unpatched") is True
    assert Hand.addPlayer is original
    assert_clean(job)


@pytest.mark.parametrize("first", ["A", "B"], ids=["A-first", "B-first"])
def test_c02_two_batches_finish_in_either_order(tmp_path, qtbot, isolated_qt_jobs, first):
    original = Hand.addPlayer
    other = STUD_HI_HAND
    for name in PLAYERS:
        other = other.replace(name, "Other" + name)
    sources = {"A": source_file(tmp_path, "a.txt"), "B": source_file(tmp_path, "b.txt", other)}
    jobs, gates, infos = {}, {}, {}
    for actor in ("A", "B"):
        jobs[actor], gates[actor] = isolated_qt_jobs(sources[actor])
        infos[actor] = wait_file(qtbot, gates[actor], "worker")
        assert wait_file(qtbot, gates[actor], "collecting") is True
    assert infos["A"]["pid"] != infos["B"]["pid"]
    assert infos["A"]["data"] != infos["B"]["data"]
    assert jobs["A"]._session.job.path != jobs["B"]._session.job.path
    second = "B" if first == "A" else "A"
    release(gates[first])
    wait_done(qtbot, jobs[first])
    assert not jobs[second].done()
    release(gates[second])
    wait_done(qtbot, jobs[second])
    for actor in ("A", "B"):
        expected = set(PLAYERS) if actor == "A" else {"Other" + name for name in PLAYERS}
        preview = jobs[actor].result()
        assert preview.report.ready
        assert set(preview.mapping["names"]) == expected
        assert set(wait_file(qtbot, gates[actor], "seated")) == expected
        assert wait_file(qtbot, gates[actor], "unpatched") is True
    assert Hand.addPlayer is original
    for job in jobs.values():
        assert_clean(job)


def test_c03_exception_after_collection_is_redacted(tmp_path, qtbot, isolated_qt_jobs):
    original = Hand.addPlayer
    source = source_file(tmp_path, f"{MARKER}.txt")
    job, gate = isolated_qt_jobs(source, "double-fail")
    failed, finished = QSignalSpy(job.failed), QSignalSpy(job.finished)
    wait_file(qtbot, gate, "collecting")
    release(gate)
    wait_done(qtbot, job)
    assert failed.count() == 1 and finished.count() == 0
    with pytest.raises(BatchError) as error:
        job.result()
    assert MARKER not in str(error.value)
    with pytest.raises(BatchError):
        job.save(tmp_path / "never")
    assert not (tmp_path / "never").exists()
    assert Hand.addPlayer is original
    assert_clean(job)
    assert import_hands(tmp_path, source_file(tmp_path, "live.txt", HOLDEM_HAND))


@pytest.mark.parametrize("phase", ["scan", "parse", "transform", "validate", "staging"])
def test_c04_cancel_at_each_phase(tmp_path, qtbot, isolated_qt_jobs, phase):
    source = source_file(tmp_path)
    original = source.read_bytes()
    mapping = tmp_path / "mapping.json"
    mapping.write_text("synthetic previous mapping", encoding="utf-8")
    job, gate = isolated_qt_jobs(source, "double-phase", phase, BatchOptions(mapping_path=mapping))
    failed, progressed = QSignalSpy(job.failed), QSignalSpy(job.progressed)
    assert wait_file(qtbot, gate, "phase") == phase
    responsive = []
    QTimer.singleShot(0, lambda: responsive.append(True))
    qtbot.waitUntil(lambda: bool(responsive), timeout=5000)
    job.cancel()
    wait_done(qtbot, job)
    assert failed.count() == 1 and progressed.count() >= 1
    with pytest.raises(BatchError, match="worker.cancelled"):
        job.result()
    assert source.read_bytes() == original
    assert mapping.read_text(encoding="utf-8") == "synthetic previous mapping"
    assert not (tmp_path / "saved").exists()
    assert_clean(job)
    retry, _ = isolated_qt_jobs(source, "double-ok")
    wait_done(qtbot, retry)
    assert retry.result().report.ready
    assert_clean(retry)


def test_c05_kill_worker_during_partial_write(tmp_path, qtbot, isolated_qt_jobs):
    source = source_file(tmp_path)
    original = source.read_bytes()
    job, gate = isolated_qt_jobs(source, "double-write")
    failed = QSignalSpy(job.failed)
    info = wait_file(qtbot, gate, "worker")
    assert wait_file(qtbot, gate, "writing") is True
    assert info["pid"] == job._process.processId()
    job._process.kill()
    wait_done(qtbot, job)
    assert failed.count() == 1
    with pytest.raises(BatchError):
        job.save(tmp_path / "saved")
    assert not (tmp_path / "saved").exists()
    assert source.read_bytes() == original
    assert_clean(job)
    assert import_hands(tmp_path, source_file(tmp_path, "live.txt", HOLDEM_HAND))


def test_c06_inactive_cash_seat_is_masked(tmp_path, qtbot, isolated_qt_jobs):
    # Real parser, scripted transform. Full policy coverage is tested separately.
    source = source_file(tmp_path, text=TEXT)
    job, gate = isolated_qt_jobs(source)
    wait_file(qtbot, gate, "collecting")
    release(gate)
    wait_done(qtbot, job)
    preview = job.result()
    assert preview.report.ready
    assert "SyntheticIdle" in wait_file(qtbot, gate, "seated")
    output = (preview.staging_dir / "out" / "hands_0.txt").read_text(encoding="utf-8")
    names = preview.mapping["names"]
    assert all(name not in output for name in ("SyntheticAlice", "SyntheticBob", "SyntheticIdle"))
    (tmp_path / "config").mkdir()
    config = anonymize_hh._temp_config(tmp_path / "config")
    parsed = PokerStars(config=config, autostart=False).processHand(output)
    assert names["SyntheticIdle"] not in [player[1] for player in parsed.players]
    assert {player[1] for player in parsed.players} == {names["SyntheticAlice"], names["SyntheticBob"]}
    assert_clean(job)


def test_c07_live_error_history_is_unchanged(tmp_path, qtbot, isolated_qt_jobs):
    source = source_file(tmp_path)
    live, control = get_improved_error_handler(), ImprovedErrorHandler()
    path = str(source)
    assert path not in live.error_history
    for handler in (live, control):
        for _ in range(handler.temporary_error_threshold - 1):
            handler.record_error(path, "error", "incomplete", "")
    job, gate = isolated_qt_jobs(source, "double-fail")
    wait_file(qtbot, gate, "collecting")
    for message in ("incomplete", "timeout", "invalid format"):
        observed = live.record_error(path, "error", message, "")
        expected = control.record_error(path, "error", message, "")
        assert observed.severity == expected.severity
        assert live.should_reset_file_position(path, observed) == control.should_reset_file_position(path, expected)
        assert live.should_retry_import(path, observed) == control.should_retry_import(path, expected)
    release(gate)
    wait_done(qtbot, job)
    assert live.get_error_statistics(path) == control.get_error_statistics(path)
    live.cleanup_file_history(path)
    assert_clean(job)


def test_c08_no_marker_in_status_or_failure(tmp_path, qtbot, isolated_qt_jobs):
    source = source_file(tmp_path, f"{MARKER}.txt", STUD_HI_HAND.replace("Alice", MARKER))
    job, _gate = isolated_qt_jobs(source, "double-leak")
    wait_done(qtbot, job)
    preview = job.result()
    assert MARKER not in repr(preview.report)
    assert MARKER not in repr(job.poll())
    assert bytes(job._process.readAllStandardError().data()) == b""
    assert MARKER not in repr(job._session._final)
    for path in job._session.job.data.rglob("*"):
        if path.is_file():
            assert MARKER.encode() not in path.read_bytes()
    assert_clean(job)


@pytest.mark.usefixtures("isolated_qt_jobs")
def test_c09_real_source_worker_dispatch_fails_closed_or_validates(tmp_path, qtbot, monkeypatch):
    command = client.python_module_command(worker.MODULE)
    monkeypatch.setattr(client, "_worker_command", lambda: command)
    job = QtBatchJob.start_preview([source_file(tmp_path)], BatchOptions())
    try:
        assert job._process.program() == command[0]
        assert job._process.arguments() == command[1:]
        wait_done(qtbot, job)
        preview = job.result()
        assert isinstance(preview, PreviewResult)
        # The contributor stages are now integrated independently of packaging.
        assert preview.report.ready, preview.report
    finally:
        assert_clean(job)
    # Frozen executables are covered by separately executed packaging smoke tests.


def test_c10_repeated_success_failure_cancel_and_retry(tmp_path, qtbot, isolated_qt_jobs):
    original = Hand.addPlayer
    for mode in ("double-ok", "double-fail", "double-phase", "double-write", "double-ok"):
        job, gate = isolated_qt_jobs(source_file(tmp_path), mode, "scan" if mode == "double-phase" else None)
        if mode == "double-fail":
            wait_file(qtbot, gate, "collecting")
            release(gate)
        elif mode == "double-phase":
            wait_file(qtbot, gate, "phase")
            job.cancel()
        elif mode == "double-write":
            wait_file(qtbot, gate, "writing")
            job._process.kill()
        wait_done(qtbot, job)
        assert Hand.addPlayer is original
        if mode == "double-ok":
            assert job.result().report.ready
        else:
            with pytest.raises(BatchError):
                job.result()
        assert_clean(job)


def test_c11_collision_does_not_affect_another_job(tmp_path, qtbot, isolated_qt_jobs):
    source = source_file(tmp_path)
    bad, bad_gate = isolated_qt_jobs(source, "double-collision")
    good, good_gate = isolated_qt_jobs(source)
    assert wait_file(qtbot, bad_gate, "collision") is True
    assert wait_file(qtbot, good_gate, "collecting") is True
    release(bad_gate)
    wait_done(qtbot, bad)
    assert wait_file(qtbot, bad_gate, "collision_detected") is True
    with pytest.raises(BatchError):
        bad.result()
    assert not good.done()
    release(good_gate)
    wait_done(qtbot, good)
    assert good.result().report.ready
    assert_clean(bad)
    assert_clean(good)


def test_c12_parent_method_identity_across_lifecycle(tmp_path, qtbot, isolated_qt_jobs):
    original = Hand.addPlayer
    job, gate = isolated_qt_jobs(source_file(tmp_path))
    assert Hand.addPlayer is original
    assert wait_file(qtbot, gate, "collecting") is True
    assert Hand.addPlayer is original
    release(gate)
    wait_done(qtbot, job)
    assert job.result().report.ready
    assert wait_file(qtbot, gate, "unpatched") is True
    assert Hand.addPlayer is original
    assert_clean(job)
    assert Hand.addPlayer is original


@pytest.mark.skipif(not HAS_BUSINESS, reason="independent Wave 1 business modules not integrated")
@pytest.mark.parametrize("first", ["A", "B"], ids=["A-first", "B-first"])
def test_real_engine_qprocess_overlap_and_save(tmp_path, qtbot, isolated_qt_jobs, first):
    """Full engine and transport, including an independently parsed live hand."""
    original = Hand.addPlayer
    other = STUD_HI_HAND
    for name in PLAYERS:
        other = other.replace(name, "Other" + name)
    sources = {"A": source_file(tmp_path, "a.txt"), "B": source_file(tmp_path, "b.txt", other)}
    before = {actor: path.read_bytes() for actor, path in sources.items()}
    live = source_file(tmp_path, "live.txt", HOLDEM_HAND)
    control = import_hands(tmp_path, live)
    jobs, gates, infos = {}, {}, {}
    for actor in ("A", "B"):
        jobs[actor], gates[actor] = isolated_qt_jobs(sources[actor], "real-seat")
        infos[actor] = wait_file(qtbot, gates[actor], "worker")
        assert wait_file(qtbot, gates[actor], "collecting") is True
    assert infos["A"]["pid"] != infos["B"]["pid"]
    assert infos["A"]["data"] != infos["B"]["data"]
    assert import_hands(tmp_path, live) == control
    assert Hand.addPlayer is original

    second = "B" if first == "A" else "A"
    release(gates[first])
    wait_done(qtbot, jobs[first])
    assert not jobs[second].done()
    release(gates[second])
    wait_done(qtbot, jobs[second])
    for actor in ("A", "B"):
        preview = jobs[actor].result()
        assert preview.report.ready
        expected = set(PLAYERS) if actor == "A" else {"Other" + name for name in PLAYERS}
        assert expected <= set(preview.mapping["names"])
        destination = tmp_path / f"saved-{actor}"
        jobs[actor].save(destination)
        output = "".join(path.read_text(encoding="utf-8") for path in destination.iterdir())
        assert all(name not in output for name in expected)
        assert sources[actor].read_bytes() == before[actor]
        assert_clean(jobs[actor])
    assert Hand.addPlayer is original


@pytest.mark.skipif(not HAS_BUSINESS, reason="independent Wave 1 business modules not integrated")
@pytest.mark.parametrize("phase", ["inventory", "parse", "transform", "validate", "staging"])
def test_real_engine_cancel_at_each_phase(tmp_path, qtbot, isolated_qt_jobs, phase):
    sources = [source_file(tmp_path, "stud.txt"), source_file(tmp_path, "holdem.txt", HOLDEM_HAND)]
    before = [path.read_bytes() for path in sources]
    mapping = tmp_path / "previous.json"
    previous = '{"format":"fpdb-hh-batch-map/1","names":{}}'
    mapping.write_text(previous, encoding="utf-8")
    mode = "real-seat" if phase == "parse" else "real-phase"
    job, gate = isolated_qt_jobs(sources, mode, phase, BatchOptions(mapping_path=mapping))
    if phase == "parse":
        assert wait_file(qtbot, gate, "collecting") is True
    else:
        assert wait_file(qtbot, gate, "phase") == phase
    if phase == "staging":
        assert any((job._session.job.stage / "out").iterdir())
    job.cancel()
    release(gate)
    wait_done(qtbot, job)
    with pytest.raises(BatchError, match="worker.cancelled"):
        job.result()
    assert [path.read_bytes() for path in sources] == before
    assert mapping.read_text(encoding="utf-8") == previous
    assert_clean(job)


@pytest.mark.skipif(not HAS_BUSINESS, reason="independent Wave 1 business modules not integrated")
def test_real_engine_failure_during_parse_is_private_and_does_not_change_live_retry(tmp_path, qtbot, isolated_qt_jobs):
    source = source_file(tmp_path, f"{MARKER}.txt", STUD_HI_HAND.replace("Alice", MARKER))
    live, control = get_improved_error_handler(), ImprovedErrorHandler()
    path = str(source)
    for handler in (live, control):
        for _ in range(handler.temporary_error_threshold - 1):
            handler.record_error(path, "error", "incomplete", "")
    try:
        job, gate = isolated_qt_jobs(source, "real-fail")
        assert wait_file(qtbot, gate, "collecting") is True
        for message in ("incomplete", "timeout", "invalid format"):
            actual = live.record_error(path, "error", message, "")
            expected = control.record_error(path, "error", message, "")
            assert actual.severity == expected.severity
            assert live.should_reset_file_position(path, actual) == control.should_reset_file_position(path, expected)
            assert live.should_retry_import(path, actual) == control.should_retry_import(path, expected)
        release(gate)
        wait_done(qtbot, job)
        preview = job.result()
        assert isinstance(preview, PreviewResult)
        assert not preview.report.ready
        assert MARKER not in repr(preview.report)
        assert MARKER not in repr(job.poll())
        assert MARKER not in repr(job._session._final)
        assert live.get_error_statistics(path) == control.get_error_statistics(path)
        with pytest.raises(BatchError):
            job.save(tmp_path / "never")
        assert not (tmp_path / "never").exists()
        assert_clean(job)
    finally:
        live.cleanup_file_history(path)
