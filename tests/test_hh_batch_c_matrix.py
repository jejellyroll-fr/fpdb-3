"""C01-C12, the isolation contract of one worker process per batch (#1626).

Each case runs over the ``subprocess`` transport and, marked ``qt``, over the
desktop's ``QProcess``. Overlap is arranged with file barriers, never timing.
The worker is real, with the scripted engine of ``hh_isolation_double``; the
converter and the #735 engine it runs are the real ones. All data is synthetic
or the repository's public fixtures. Packaged builds are not exercised here.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from fpdb_3_legacy import anonymize_hh
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hh_batch import client, staging, worker
from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, PreviewResult, Profile
from fpdb_3_legacy.ImprovedErrorHandler import get_improved_error_handler
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.hh_isolation_double import ALIASES, MARKER
from tests.helpers.hh_synthetic import HOLDEM_HAND, STUD_HI_HAND
from tests.test_anonymize_hh import CASH, _sitting_out_names

OTHERS = {"Alice": "Xavier", "Bob": "Yvonne", "Charlie": "Zoran", "David": "Wanda", "Emma": "Ulrich"}
DOUBLE = [sys.executable, "-m", "tests.helpers.hh_isolation_double"]
ORIGINAL_ADD_PLAYER = Hand.addPlayer


def _unpatched() -> None:
    """The C12 checkpoint: the parent's method is the very same object."""
    assert Hand.addPlayer is ORIGINAL_ADD_PLAYER


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    temp, home = tmp_path / "systemp", tmp_path / "home"
    temp.mkdir()
    home.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setenv("TMPDIR", str(temp))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(client, "_worker_command", lambda: list(DOUBLE))
    monkeypatch.setattr(client, "CANCEL_GRACE_SECONDS", 0.5)
    _unpatched()
    yield
    client.close_all()
    _unpatched()


@pytest.fixture(params=["subprocess", pytest.param("qprocess", marks=pytest.mark.qt)])
def transport(request: pytest.FixtureRequest):
    if request.param == "subprocess":
        return client.BatchJob
    request.getfixturevalue("qapp")
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    return QtBatchJob


@pytest.fixture
def start(transport, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Start a preview with a behaviour and, for overlaps, a barrier folder."""

    def launch(mode: str, paths, barrier: str = "barrier", **options):
        folder = tmp_path / barrier
        folder.mkdir(exist_ok=True)
        for leftover in folder.iterdir():
            leftover.unlink()
        monkeypatch.setenv("HH_DOUBLE", mode)
        monkeypatch.setenv("HH_BARRIER", str(folder))
        return transport.start_preview(paths, BatchOptions(**options)), folder

    return launch


def _until(condition, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        if "PySide6.QtCore" in sys.modules:
            from PySide6.QtCore import QCoreApplication

            if QCoreApplication.instance() is not None:
                QCoreApplication.processEvents()
        time.sleep(0.01)


def _reached(barrier: Path, name: str) -> None:
    _until((barrier / name).exists)


def _go(barrier: Path) -> None:
    (barrier / "go").touch()


def _finish(job) -> PreviewResult:
    _until(job.done)
    return job.result()


def _failure(job) -> BatchError:
    _until(job.done)
    with pytest.raises(BatchError) as caught:
        job.result()
    return caught.value


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _renamed(text: str) -> str:
    for name, other in OTHERS.items():
        text = text.replace(name, other)
    return text.replace("880000000002", "770000000002")


def _source(tmp_path: Path, name: str = "in", text: str = STUD_HI_HAND) -> Path:
    return _write(tmp_path / name / "hh.txt", text)


def _jobs() -> list[str]:
    return sorted(path.name for path in staging.staging_root().glob("job-*"))


def _config(tmp_path: Path):
    folder = tmp_path / "parent-config"
    folder.mkdir(exist_ok=True)
    return anonymize_hh._temp_config(folder)


def _live_import(config, path: Path) -> list:
    """What an auto-import thread of the GUI does; returns seats, actions, totals."""
    seen: list = []

    def run() -> None:
        for hand in PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands():
            hand.totalPot()
            seen.append(([tuple(player[:3]) for player in hand.players], hand.actions, hand.totalpot))

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(60)
    assert seen
    return seen


def test_c01_an_auto_import_during_seat_collection_sees_nothing_of_the_batch(tmp_path: Path, start) -> None:
    config = _config(tmp_path)
    unrelated = _source(tmp_path, "live", _renamed(HOLDEM_HAND))
    control = _live_import(config, unrelated)

    job, barrier = start("parse", [_source(tmp_path)])
    _reached(barrier, "collecting")
    _unpatched()
    during = _live_import(config, unrelated)
    _go(barrier)
    _finish(job)

    assert during == control
    assert not any((tmp_path / "home").rglob("*"))  # the worker used its own data folder
    assert set(json.loads((barrier / "seated").read_text())) == set(ALIASES)
    assert json.loads((barrier / "unpatched").read_text()) is True


@pytest.mark.parametrize("order", [(0, 1), (1, 0)], ids=["first-first", "second-first"])
def test_c02_simultaneous_batches_stay_apart_in_both_finishing_orders(tmp_path: Path, start, order) -> None:
    sources = [_source(tmp_path, "a"), _source(tmp_path, "b", _renamed(HOLDEM_HAND))]
    batches = [start("parse", [source], f"barrier-{index}") for index, source in enumerate(sources)]
    for _, barrier in batches:
        _reached(barrier, "collecting")
    previews = {}
    for index in order:
        job, barrier = batches[index]
        _go(barrier)
        previews[index] = _finish(job)
        _unpatched()

    expected = [set(ALIASES), set(OTHERS.values())]
    for index, (job, barrier) in enumerate(batches):
        assert set(json.loads((barrier / "seated").read_text())) == expected[index]
        assert set(previews[index].mapping["names"]) == expected[index]
        assert [item.path for item in previews[index].items] == [sources[index]]
        assert [event.total for event in job.poll()] == [1]
    assert previews[0].staging_dir != previews[1].staging_dir


def test_c03_a_parser_exception_after_collection_is_redacted_and_harmless(tmp_path: Path, start) -> None:
    config = _config(tmp_path)
    unrelated = _source(tmp_path, "live", _renamed(HOLDEM_HAND))
    control = _live_import(config, unrelated)
    before = (tmp_path / "parent-config" / "HUD_config.xml").read_bytes()
    source = _source(tmp_path)

    job, barrier = start("fail-after-collecting", [source])
    error = _failure(job)

    assert (barrier / "collected").exists()
    assert error.code == "worker.internal"
    assert MARKER not in str(error.params) and str(source) not in str(error.params)
    assert (tmp_path / "parent-config" / "HUD_config.xml").read_bytes() == before
    _unpatched()
    assert _live_import(config, unrelated) == control
    retry, _ = start("ok", [source])
    assert _finish(retry).report.ready


@pytest.mark.parametrize(("mode", "reached"), [("parse", "collecting"), ("cancel-while-staging", "staged")])
def test_c04_cancel_mid_parse_and_during_staging(tmp_path: Path, start, mode: str, reached: str) -> None:
    mapping = _write(tmp_path / "maps" / "map.json", '{"format": "fpdb-hh-batch-map/1", "names": {}}')
    before = mapping.read_bytes()
    source = _source(tmp_path)

    job, barrier = start(mode, [source], mapping_path=mapping)
    _reached(barrier, reached)
    job.cancel()

    assert _failure(job).code == "worker.cancelled"
    with pytest.raises(BatchError):
        job.save(tmp_path / "saved")
    assert not (tmp_path / "saved").exists()
    assert mapping.read_bytes() == before
    assert _jobs() == []
    _unpatched()
    retry, _ = start("ok", [source], mapping_path=mapping)
    _finish(retry)
    retry.save(tmp_path / "saved")
    assert (tmp_path / "saved" / "hands_0.txt").is_file()


def test_c05_a_worker_killed_during_a_write_leaves_the_application_usable(tmp_path: Path, start, transport) -> None:
    config = _config(tmp_path)
    source = _source(tmp_path)
    job, barrier = start("write-barrier", [source])
    _reached(barrier, "writing")

    job._process.kill()
    error = _failure(job)

    assert error.code == "worker.crashed"
    with pytest.raises(BatchError):
        job.save(tmp_path / "saved")
    assert not (tmp_path / "saved").exists()
    assert _jobs() == []
    _unpatched()
    assert _live_import(config, source)
    if transport is not client.BatchJob:
        from PySide6.QtCore import QTimer

        fired: list[bool] = []
        QTimer.singleShot(0, lambda: fired.append(True))
        _until(lambda: fired)


def test_c06_a_player_sitting_out_is_masked_and_absent_from_the_active_players(tmp_path: Path, start) -> None:
    text = CASH.read_text(encoding="utf-8")
    source = _write(tmp_path / "in" / "cash.txt", text)
    sitting_out = _sitting_out_names(text)
    assert sitting_out

    job, _ = start("fixture", [source], profile=Profile.DEVELOPER_FIXTURE, room="Unibet")
    preview = _finish(job)
    job.save(tmp_path / "saved")

    output = (tmp_path / "saved" / "hands_0.txt").read_text(encoding="utf-8")
    assert not any(name in output for name in sitting_out)
    aliases = {preview.mapping["names"][name] for name in sitting_out}
    assert _sitting_out_names(output) == aliases
    from fpdb_3_legacy.UnibetToFpdb import Unibet

    hands = Unibet(config=_config(tmp_path), in_path=str(tmp_path / "saved" / "hands_0.txt"), autostart=True)
    everyone = [{player[1] for player in hand.players} for hand in hands.getProcessedHands()]
    assert everyone and any(aliases - players for players in everyone)


def test_c07_a_private_parse_failure_leaves_the_live_error_history_alone(tmp_path: Path, start) -> None:
    config = _config(tmp_path)
    # A good hand, then one still being written: the retry and reset case.
    shared = _write(
        tmp_path / "in" / "hh.txt", HOLDEM_HAND + "\n\n" + STUD_HI_HAND.split("*** SUMMARY ***", maxsplit=1)[0]
    )
    handler = get_improved_error_handler()

    def import_once() -> tuple:
        handler.cleanup_file_history(str(shared))
        PokerStars(config=config, in_path=str(shared), autostart=True)
        history = handler.error_history.get(str(shared), [])
        return (
            handler.get_error_statistics(str(shared)),
            [(e.error_type, e.severity, e.retry_count) for e in history],
            [handler.should_retry_import(str(shared), e) for e in history],
            [handler.should_reset_file_position(str(shared), e) for e in history],
        )

    control = import_once()
    assert control[1], "the broken hand must reach the error history"
    before = {path: list(errors) for path, errors in handler.error_history.items()}

    job, _ = start("fail-after-collecting", [shared])
    assert _failure(job).code == "worker.internal"

    assert handler.error_history == before
    assert import_once() == control
    handler.cleanup_file_history(str(shared))


@pytest.mark.parametrize("mode", ["leak", "boom", "fail-after-collecting"])
def test_c08_secret_markers_reach_nothing_the_application_keeps(
    tmp_path: Path, start, mode: str, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture
) -> None:
    text = f"PokerStars Hand #880000000009: {MARKER} broken\n\n" if mode == "leak" else STUD_HI_HAND
    source = _write(tmp_path / MARKER / f"{MARKER}.txt", text)
    received = bytearray()
    feed = client.Session.feed
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(client.Session, "feed", lambda self, data: (received.extend(data), feed(self, data))[1])
        job, _ = start(mode, [source])
        error = _failure(job)
    progress = job.poll()
    captured = capfd.readouterr()

    assert b'"failed"' in received
    for kept in (bytes(received).decode(), str(progress), str(error), str(error.params), caplog.text):
        assert MARKER not in kept
    assert MARKER not in captured.out + captured.err
    assert _jobs() == []


def test_c09_one_fixed_worker_per_batch_from_source(tmp_path: Path, transport, monkeypatch) -> None:
    """Source launch only. A packaged build is NOT RUN here."""
    launches: list[list[str]] = []

    def command() -> list[str]:
        argv = client.python_module_command(worker.MODULE)
        launches.append(argv)
        return argv

    monkeypatch.setattr(client, "_worker_command", command)
    preview = PreviewResult(client.BatchReport(Profile.CONTRIBUTOR, cancelled=True), staging_dir=tmp_path)

    job = transport.start_package(preview, [], tmp_path / "x.zip")

    assert _failure(job).code == "save.not_ready"  # answered by the real worker
    assert launches == [[sys.executable, "-u", "-m", "fpdb_3_legacy.hh_batch.worker"]]
    assert (Path(anonymize_hh.__file__).with_name("HUD_config.xml.example")).is_file()


def test_c10_repeated_jobs_leave_nothing_behind(tmp_path: Path, start) -> None:
    jobs = []
    for round_number in range(2):
        for mode in ("ok", "boom", "hang"):
            source = _source(tmp_path, f"in-{round_number}-{mode}")
            job, _ = start(mode, [source])
            jobs.append(job)
            if mode == "hang":
                _until(job.poll)
                job.cancel()
                assert _failure(job).code == "worker.cancelled"
            elif mode == "boom":
                assert _failure(job).code == "worker.internal"
            else:
                preview = _finish(job)
                assert [item.path for item in preview.items] == [source]
                assert set(preview.mapping["names"]) == set(ALIASES)
            job.close()
            _unpatched()

    assert _jobs() == []
    assert not client._open_jobs
    assert all(job._session.finished and job._session.closed for job in jobs)


def test_c11_a_duplicate_seat_identity_rejects_only_its_own_batch(tmp_path: Path, start) -> None:
    config = _config(tmp_path)
    unrelated = _source(tmp_path, "live", _renamed(HOLDEM_HAND))
    control = _live_import(config, unrelated)
    collapsed = STUD_HI_HAND.replace("Seat 2: Bob (", "Seat 2: Alice (")
    valid, valid_barrier = start("parse", [_source(tmp_path, "good")], "good-barrier")
    bad, bad_barrier = start("parse", [_source(tmp_path, "bad", collapsed)], "bad-barrier")
    _reached(valid_barrier, "collecting")
    _reached(bad_barrier, "collecting")

    during = _live_import(config, unrelated)
    _go(bad_barrier)
    assert _failure(bad).code == "worker.internal"
    _go(valid_barrier)

    assert _finish(valid).report.ready
    assert during == control == _live_import(config, unrelated)


@pytest.mark.parametrize("ending", ["success", "exception", "cancel", "crash"])
def test_c12_the_parent_method_is_the_original_at_every_checkpoint(tmp_path: Path, start, ending: str) -> None:
    _unpatched()  # before launch
    mode = "fail-after-collecting" if ending == "exception" else "parse"
    job, barrier = start(mode, [_source(tmp_path)])
    if ending != "exception":
        _reached(barrier, "collecting")  # during the parse
    _unpatched()
    if ending == "success":
        _go(barrier)
        _finish(job)
    elif ending == "exception":
        _failure(job)
    elif ending == "cancel":
        job.cancel()
        _failure(job)
    else:
        job._process.kill()
        _failure(job)
    _unpatched()


@pytest.mark.qt
def test_the_qt_job_signals_and_saves_from_a_thread(tmp_path: Path, qapp, monkeypatch) -> None:
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    monkeypatch.setenv("HH_DOUBLE", "ok")
    seen: list = []
    job = QtBatchJob.start_preview([_source(tmp_path)], BatchOptions())
    job.progressed.connect(lambda: seen.append("progressed"))
    job.finished.connect(lambda: seen.append("finished"))
    job.failed.connect(seen.append)
    with pytest.raises(BatchError, match="worker.still_running"):
        job.result()  # never blocks the event loop
    _until(job.done)
    qapp.processEvents()

    assert seen[-1] == "finished"
    assert "progressed" in seen
    saved: list = []
    thread = threading.Thread(target=lambda: saved.append(job.save(tmp_path / "saved")))
    thread.start()
    thread.join(60)
    assert saved[0].ready

    monkeypatch.setenv("HH_DOUBLE", "error")
    failing = QtBatchJob.start_preview([_source(tmp_path)], BatchOptions())
    codes: list[str] = []
    failing.failed.connect(codes.append)
    _until(failing.done)
    assert codes == ["privacy.unknown_line"]


@pytest.mark.usefixtures("qapp")
@pytest.mark.qt
def test_a_qt_worker_that_cannot_start_is_reported(tmp_path: Path, monkeypatch) -> None:
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    monkeypatch.setattr(client, "_worker_command", lambda: [os.fspath(tmp_path / "missing")])
    job = QtBatchJob.start_preview([_source(tmp_path)], BatchOptions())
    _until(job.done)

    with pytest.raises(BatchError, match="worker.start_failed"):
        job.result()
    assert _jobs() == []
