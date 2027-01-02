"""Publication runs in the real worker, including source checks and cancellation."""

import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.hh_batch import client, staging
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    BatchReport,
    FileResult,
    FileState,
    InputStatus,
    PreviewResult,
    Profile,
    SourceItem,
)


@pytest.fixture
def reviewed(tmp_path, monkeypatch):
    private = tmp_path / "private"
    private.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(private))
    for key in ("TMPDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "FPDB_DATA_DIR"):
        monkeypatch.setenv(key, str(private))
    source = tmp_path / "source.txt"
    source.write_bytes(b"synthetic source")
    owner = staging.create_job()
    (owner.stage / "out").mkdir()
    output = owner.stage / "out" / "hands_0.txt"
    output.write_bytes(b"masked output")
    staging.record_inputs(owner.stage, [source])
    mapping = tmp_path / "private-map.json"
    mapping.write_text('{"format":"fpdb-hh-batch-map/1","names":{"Synthetic":"alice"}}', encoding="utf-8")
    preview = PreviewResult(
        report=BatchReport(Profile.CONTRIBUTOR, (FileResult(0, FileState.VALIDATED, "hands_0.txt", hands=1),)),
        items=(SourceItem(0, source, InputStatus.SUPPORTED, sha256=hashlib.sha256(source.read_bytes()).hexdigest()),),
        staging_dir=owner.stage,
        mapping={"names": {"Synthetic": "alice"}},
        options=BatchOptions(mapping_path=mapping),
        output_sha256={0: hashlib.sha256(output.read_bytes()).hexdigest()},
    )
    yield preview, source, output, mapping
    owner.release()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs POSIX FIFOs")
def test_source_replaced_by_fifo_is_rejected_without_blocking(reviewed):
    preview, source, _output, _mapping = reviewed
    source.unlink()
    os.mkfifo(source)
    with pytest.raises(BatchError, match="save.source_changed") as error:
        staging.check_sources(preview)
    assert error.value.params == {"file_ordinal": 0}


@pytest.mark.parametrize("change", ["grow", "replace"])
def test_source_changed_during_hash_is_rejected(reviewed, monkeypatch, change):
    preview, source, _output, _mapping = reviewed
    read = os.read
    changed = False

    def mutate_after_read(fd, size):
        nonlocal changed
        data = read(fd, size)
        if not changed:
            changed = True
            if change == "grow":
                with source.open("ab") as stream:
                    stream.write(b"extra")
            else:
                replacement = source.with_suffix(".replacement")
                replacement.write_bytes(data)
                replacement.replace(source)
        return data

    monkeypatch.setattr(os, "read", mutate_after_read)
    with pytest.raises(BatchError, match="save.source_changed"):
        staging.check_sources(preview)


def test_source_hash_respects_size_limit(reviewed, monkeypatch):
    from fpdb_3_legacy.hh_batch import inventory

    preview, _source, _output, _mapping = reviewed
    monkeypatch.setattr(inventory, "MAX_FILE_SIZE", 2)
    with pytest.raises(BatchError, match="save.source_changed"):
        staging.check_sources(preview)


def test_staged_output_replaced_before_open_is_rejected(reviewed, monkeypatch):
    preview, _source, output, _mapping = reviewed
    replacement = output.with_suffix(".replacement")
    replacement.write_bytes(output.read_bytes())
    open_file = os.open

    def replace_before_open(path, flags, *args, **kwargs):
        if Path(path) == output:
            replacement.replace(output)
        return open_file(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", replace_before_open)
    with pytest.raises(BatchError, match="save.staging_invalid") as error:
        staging.read_validated_outputs(preview)
    assert error.value.params == {"file_ordinal": 0}


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs POSIX FIFOs")
def test_staged_output_replaced_by_fifo_does_not_block(reviewed, monkeypatch):
    preview, _source, output, _mapping = reviewed
    open_file = os.open

    def replace_before_open(path, flags, *args, **kwargs):
        if Path(path) == output:
            assert flags & os.O_NONBLOCK
            output.unlink()
            os.mkfifo(output)
        return open_file(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", replace_before_open)
    with pytest.raises(BatchError, match="save.staging_invalid"):
        staging.read_validated_outputs(preview)


@pytest.mark.parametrize("change", ["grow", "replace"])
def test_staged_output_changed_during_read_is_rejected(reviewed, monkeypatch, change):
    if change == "replace" and os.name == "nt":
        pytest.skip("Windows may deny replacing an open file")
    preview, _source, output, _mapping = reviewed
    read = os.read
    changed = False

    def mutate_after_read(fd, size):
        nonlocal changed
        data = read(fd, size)
        if not changed:
            changed = True
            if change == "grow":
                with output.open("ab") as stream:
                    stream.write(b"extra")
            else:
                replacement = output.with_suffix(".replacement")
                replacement.write_bytes(data)
                replacement.replace(output)
        return data

    monkeypatch.setattr(os, "read", mutate_after_read)
    with pytest.raises(BatchError, match="save.staging_changed"):
        staging.read_validated_outputs(preview)


def test_save_checks_sources_only_in_worker(tmp_path, reviewed, monkeypatch):
    preview, source, output, mapping = reviewed
    original_open = Path.open

    def forbid_private_reads(path, *args, **kwargs):
        assert path not in (source, output), "the caller read private hand data"
        return original_open(path, *args, **kwargs)

    destination = tmp_path / "saved"
    with monkeypatch.context() as guarded:
        guarded.setattr(Path, "open", forbid_private_reads)
        with client.BatchJob.start_save(preview, destination) as job:
            result = job.result(30)
            assert isinstance(result, BatchReport) and result == preview.report
    assert (destination / "hands_0.txt").read_bytes() == b"masked output"
    assert source.read_bytes() == b"synthetic source"
    assert mapping.exists()


def test_save_rejects_source_changed_after_review(tmp_path, reviewed):
    preview, source, _output, mapping = reviewed
    previous_mapping = mapping.read_bytes()
    source.write_bytes(b"changed")
    destination = tmp_path / "saved"
    with client.BatchJob.start_save(preview, destination) as job:
        with pytest.raises(BatchError, match="save.source_changed"):
            job.result(30)
    assert not destination.exists()
    assert mapping.read_bytes() == previous_mapping
    assert not list(tmp_path.glob(f"{staging.PARTIAL_PREFIX}*"))


_BLOCK_BEFORE_COMMIT = """
import os, time
from pathlib import Path
from fpdb_3_legacy.hh_batch import staging, worker
check = staging.check_sources
def blocked(preview, *, should_cancel=None):
    Path(os.environ["SAVE_READY"]).touch()
    deadline = time.monotonic() + 30
    while not should_cancel():
        if time.monotonic() > deadline:
            raise TimeoutError
        time.sleep(0.01)
    return check(preview, should_cancel=should_cancel)
staging.check_sources = blocked
raise SystemExit(worker.main())
"""


def test_cancel_before_publication_removes_staging(tmp_path, reviewed, monkeypatch):
    preview, source, _output, mapping = reviewed
    previous_mapping = mapping.read_bytes()
    ready = tmp_path / "ready"
    monkeypatch.setenv("SAVE_READY", str(ready))
    monkeypatch.setattr(client, "_worker_command", lambda: [sys.executable, "-c", _BLOCK_BEFORE_COMMIT])
    destination = tmp_path / "saved"
    with client.BatchJob.start_save(preview, destination) as job:
        deadline = time.monotonic() + 30
        while not ready.exists() and not job.done():
            assert time.monotonic() < deadline, "save worker did not reach the barrier"
            time.sleep(0.01)
        assert ready.exists() and not destination.exists()
        job.cancel()
        with pytest.raises(BatchError, match="worker.cancelled"):
            job.result(30)
    assert not destination.exists()
    assert mapping.read_bytes() == previous_mapping
    assert source.read_bytes() == b"synthetic source"
    assert not list(tmp_path.glob(f"{staging.PARTIAL_PREFIX}*"))


@pytest.mark.qt
def test_qt_save_uses_a_real_qprocess(tmp_path, reviewed, qtbot):
    from PySide6.QtCore import QProcess

    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    preview, _source, _output, _mapping = reviewed
    job = QtBatchJob.start_save(preview, tmp_path / "saved")
    try:
        qtbot.waitUntil(job.done, timeout=30_000)
        assert job._process.state() == QProcess.ProcessState.NotRunning
        assert job.result() == preview.report
        assert (tmp_path / "saved" / "hands_0.txt").read_bytes() == b"masked output"
    finally:
        job.close()


@pytest.mark.qt
@pytest.mark.parametrize("close_during_finish", [False, True])
def test_qt_finalization_keeps_event_loop_responsive(tmp_path, reviewed, qtbot, monkeypatch, close_during_finish):
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    preview, _source, _output, _mapping = reviewed
    entered, proceed = threading.Event(), threading.Event()
    finish = client.Session.finish

    def blocked(session, *args, **kwargs):
        entered.set()
        assert proceed.wait(10)
        return finish(session, *args, **kwargs)

    monkeypatch.setattr(client.Session, "finish", blocked)
    job = QtBatchJob.start_save(preview, tmp_path / "saved")
    signals = []
    job.finished.connect(lambda: signals.append("finished"))
    job.failed.connect(lambda _code: signals.append("failed"))
    try:
        qtbot.waitUntil(entered.is_set, timeout=30_000)
        assert not job.done() and not signals
        job.cancel()  # The worker has already exited.
        if close_during_finish:
            timer = threading.Timer(0.1, proceed.set)
            timer.start()
            job.close()
            qtbot.wait(50)
            assert not signals
        else:
            proceed.set()
            qtbot.waitUntil(lambda: bool(signals), timeout=10_000)
            assert signals == ["finished"]
            assert job.result() == preview.report
    finally:
        proceed.set()
        job.close()


@pytest.mark.qt
def test_qt_close_timeout_preserves_job_until_finalization_stops(tmp_path, reviewed, qtbot, monkeypatch):
    from fpdb_3_legacy.hh_batch import qt_job

    preview, _source, _output, _mapping = reviewed
    entered, proceed = threading.Event(), threading.Event()
    finish = client.Session.finish

    def blocked(session, *args, **kwargs):
        entered.set()
        assert proceed.wait(10)
        return finish(session, *args, **kwargs)

    monkeypatch.setattr(client.Session, "finish", blocked)
    monkeypatch.setattr(qt_job, "_KILL_WAIT_MS", 50)
    job = qt_job.QtBatchJob.start_save(preview, tmp_path / "saved")
    try:
        qtbot.waitUntil(entered.is_set, timeout=30_000)
        directory = job._session.job.path
        with pytest.raises(BatchError, match="worker.cleanup_failed"):
            job.close()
        # The worker may already have published; the job remains owned until
        # its finalizer can safely finish.
        assert job in client._open_jobs
        proceed.set()
        qtbot.waitUntil(lambda: job._session.finished, timeout=10_000)
        job.close()
        assert not directory.exists() and not staging.lock_path(directory).exists()
    finally:
        proceed.set()
        job.close()


@pytest.mark.qt
def test_qt_close_waits_for_finisher_even_if_session_is_finished(tmp_path, reviewed, qtbot, monkeypatch):
    from fpdb_3_legacy.hh_batch import qt_job

    preview, _source, _output, _mapping = reviewed
    entered, proceed = threading.Event(), threading.Event()
    finish = client.Session.finish

    def blocked_after_finish(session, *args, **kwargs):
        finish(session, *args, **kwargs)
        entered.set()
        assert proceed.wait(10)

    monkeypatch.setattr(client.Session, "finish", blocked_after_finish)
    monkeypatch.setattr(qt_job, "_KILL_WAIT_MS", 50)
    job = qt_job.QtBatchJob.start_save(preview, tmp_path / "saved")
    try:
        qtbot.waitUntil(entered.is_set, timeout=30_000)
        assert job._session.finished and job._finisher.is_alive()
        with pytest.raises(BatchError, match="worker.cleanup_failed"):
            job.close()
        assert not job._session.closed and job in client._open_jobs
        proceed.set()
        qtbot.waitUntil(lambda: not job._finisher.is_alive(), timeout=10_000)
        job.close()
        assert job._session.closed and job not in client._open_jobs
    finally:
        proceed.set()
        job.close()


def test_concurrent_job_release_is_idempotent(monkeypatch):
    job = staging.create_job()
    barrier = threading.Barrier(2)
    locked = staging._locked

    @contextmanager
    def synchronized(path):
        if path.name == ".guard":
            barrier.wait(timeout=10)
        with locked(path):
            yield

    monkeypatch.setattr(staging, "_locked", synchronized)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(job.release) for _ in range(2)]
        for result in results:
            result.result(timeout=15)
    assert not job.path.exists() and not staging.lock_path(job.path).exists()


def test_synchronous_save_remains_compatible(tmp_path, reviewed):
    preview, _source, _output, _mapping = reviewed
    session = client.Session(staging.create_job())
    session._result = preview
    session.finished = True
    try:
        assert session.save(tmp_path / "saved") == preview.report
    finally:
        session.release()


@pytest.mark.parametrize("boundary", ["after_publish", "before_link"])
def test_new_mapping_never_replaces_a_concurrent_file(tmp_path, reviewed, monkeypatch, boundary):
    preview, _source, _output, _mapping = reviewed
    target = tmp_path / "new-private-map.json"
    preview = replace(preview, options=replace(preview.options, mapping_path=target))
    destination = tmp_path / "saved"
    publish = staging._publish_directory
    def publish_with_race(source, dest):
        if boundary == "before_link" and dest == target:
            target.write_bytes(b"unrelated file")
        publish(source, dest)
        if boundary == "after_publish" and dest == destination:
            target.write_bytes(b"unrelated file")

    monkeypatch.setattr(staging, "_publish_directory", publish_with_race)
    with pytest.raises(BatchError, match="save.mapping_conflict"):
        staging.commit(preview, destination)
    assert target.read_bytes() == b"unrelated file"
    assert not destination.exists()


def test_changed_mapping_withdraws_unchanged_published_directory(tmp_path, reviewed, monkeypatch):
    preview, _source, _output, mapping = reviewed
    destination = tmp_path / "saved"
    publish = staging._publish_directory

    def publish_with_race(source, dest):
        publish(source, dest)
        if dest == destination:
            mapping.write_bytes(b"unrelated replacement")

    monkeypatch.setattr(staging, "_publish_directory", publish_with_race)
    with pytest.raises(BatchError, match="save.mapping_conflict"):
        staging.commit(preview, destination)
    assert mapping.read_bytes() == b"unrelated replacement"
    assert not destination.exists()


def test_concurrent_publications_preserve_the_first_private_mapping(tmp_path, reviewed):
    preview, source, output, mapping = reviewed
    second_job = staging.create_job()
    try:
        (second_job.stage / "out").mkdir()
        (second_job.stage / "out" / output.name).write_bytes(output.read_bytes())
        staging.record_inputs(second_job.stage, [source])
        previews = [
            replace(preview, mapping={"names": {"New": "bob"}}),
            replace(preview, staging_dir=second_job.stage, mapping={"names": {"New": "carol"}}),
        ]
        destinations = [tmp_path / "first", tmp_path / "second"]
        start = threading.Barrier(2)

        def publish(index):
            start.wait(timeout=5)
            try:
                staging.commit(previews[index], destinations[index])
            except BatchError as error:
                return error.code
            return "saved"

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(publish, range(2)))
        assert sorted(results) == ["save.mapping_conflict", "saved"]
        winner = results.index("saved")
        assert (destinations[winner] / output.name).read_bytes() == b"masked output"
        assert not destinations[1 - winner].exists()
        assert json.loads(mapping.read_bytes())["names"] == {
            "Synthetic": "alice", "New": ("bob", "carol")[winner],
        }
        assert source.read_bytes() == b"synthetic source"
        assert output.read_bytes() == b"masked output"
    finally:
        second_job.release()


_RACE_BEFORE_COMMIT = """
import os, time
from pathlib import Path
from fpdb_3_legacy.hh_batch import staging, worker
root = Path(os.environ["SAVE_RACE_ROOT"])
commit = staging.commit
def gated(*args, **kwargs):
    (root / str(os.getpid())).touch()
    deadline = time.monotonic() + 30
    while not (root / "go").exists():
        if time.monotonic() >= deadline:
            raise TimeoutError
        time.sleep(0.01)
    return commit(*args, **kwargs)
staging.commit = gated
raise SystemExit(worker.main())
"""


def test_independent_save_workers_cannot_conflict_on_private_mapping(tmp_path, reviewed, monkeypatch):
    preview, source, output, mapping = reviewed
    gate = tmp_path / "gate"
    gate.mkdir()
    monkeypatch.setenv("SAVE_RACE_ROOT", str(gate))
    monkeypatch.setattr(client, "_worker_command", lambda: [sys.executable, "-c", _RACE_BEFORE_COMMIT])
    previews = [replace(preview, mapping={"names": {"New": alias}}) for alias in ("bob", "carol")]
    destinations = [tmp_path / "first", tmp_path / "second"]
    with client.BatchJob.start_save(previews[0], destinations[0]) as first, client.BatchJob.start_save(
        previews[1], destinations[1]
    ) as second:
        jobs = (first, second)
        deadline = time.monotonic() + 30
        while len(list(gate.iterdir())) < 2:
            assert time.monotonic() < deadline and not any(job.done() for job in jobs), "workers did not reach gate"
            time.sleep(0.01)
        (gate / "go").touch()
        outcomes = []
        for job in jobs:
            try:
                job.result(30)
            except BatchError as error:
                outcomes.append(error.code)
            else:
                outcomes.append("saved")
    assert sorted(outcomes) == ["save.mapping_conflict", "saved"]
    winner = outcomes.index("saved")
    assert (destinations[winner] / "hands_0.txt").read_bytes() == b"masked output"
    assert not destinations[1 - winner].exists()
    assert json.loads(mapping.read_bytes())["names"] == {"Synthetic": "alice", "New": ("bob", "carol")[winner]}
    assert source.read_bytes() == b"synthetic source" and output.read_bytes() == b"masked output"
    assert not list(tmp_path.glob(f"{staging.PARTIAL_PREFIX}*"))


def test_mapping_replaced_between_check_and_move_is_restored(tmp_path, reviewed, monkeypatch):
    preview, _source, _output, mapping = reviewed
    destination = tmp_path / "saved"
    publish = staging._publish_directory

    def publish_with_race(source, target):
        if source == mapping:
            mapping.write_bytes(b"foreign replacement")
        return publish(source, target)

    monkeypatch.setattr(staging, "_publish_directory", publish_with_race)
    with pytest.raises(BatchError, match="save.mapping_conflict"):
        staging.commit(preview, destination)
    assert mapping.read_bytes() == b"foreign replacement"
    assert not destination.exists()


def test_mapping_created_after_move_preserves_both_files(tmp_path, reviewed, monkeypatch):
    preview, _source, _output, mapping = reviewed
    original = mapping.read_bytes()
    destination = tmp_path / "saved"
    publish = staging._publish_directory

    def publish_with_race(source, target):
        if target == mapping and source.name == "map-private.json":
            mapping.write_bytes(b"foreign replacement")
        return publish(source, target)

    monkeypatch.setattr(staging, "_publish_directory", publish_with_race)
    with pytest.raises(BatchError, match="save.rollback_failed"):
        staging.commit(preview, destination)
    assert mapping.read_bytes() == b"foreign replacement"
    assert not destination.exists()
    backups = list(tmp_path.glob(".fpdb-anon-*/previous-private.json"))
    assert len(backups) == 1 and backups[0].read_bytes() == original
    mapping.unlink()
    assert staging._recover_transaction(preview.staging_dir)
    assert mapping.read_bytes() == original


def test_mapping_save_works_without_hardlinks(tmp_path, reviewed, monkeypatch):
    preview, _source, _output, mapping = reviewed

    def unsupported(*args, **kwargs):
        raise OSError("hard links unavailable")

    monkeypatch.setattr(staging.os, "link", unsupported)
    staging.commit(preview, tmp_path / "saved")
    assert mapping.exists()
    assert (tmp_path / "saved").is_dir()


@pytest.mark.parametrize("kind", ["hand", "tournament", "table"])
def test_stale_previews_cannot_reuse_an_allocated_alias(tmp_path, reviewed, kind):
    preview, _source, _output, mapping = reviewed
    first = replace(preview, mapping={kind: {"source-a": "1"}})
    stale = replace(preview, mapping={kind: {"source-b": "1"}})
    with client.BatchJob.start_save(first, tmp_path / "first") as job:
        job.result(30)
    saved_mapping = mapping.read_bytes()
    with client.BatchJob.start_save(stale, tmp_path / "second") as job:
        with pytest.raises(BatchError, match="save.mapping_conflict"):
            job.result(30)
    assert mapping.read_bytes() == saved_mapping
    assert (tmp_path / "first" / "hands_0.txt").is_file()
    assert not (tmp_path / "second").exists()


_KILL_BOUNDARY = """
import os, time
from pathlib import Path
from fpdb_3_legacy.hh_batch import staging, worker
phase = os.environ["SAVE_PHASE"]
target = Path(os.environ["SAVE_TARGET"])
mapping = Path(os.environ["SAVE_MAPPING"])
publish = staging._publish_directory
install = staging._install_mapping
def barrier():
    Path(os.environ["SAVE_READY"]).touch()
    time.sleep(600)
def publish_boundary(source, destination):
    if destination == target:
        if phase == "before_publish":
            barrier()
        publish(source, destination)
        if phase == "after_publish":
            barrier()
    else:
        publish(source, destination)
        if source == mapping and phase == "after_move":
            barrier()
def install_boundary(*args):
    install(*args)
    if args[1] == mapping and phase == "after_mapping":
        barrier()
staging._publish_directory = publish_boundary
staging._install_mapping = install_boundary
raise SystemExit(worker.main())
"""


@pytest.mark.parametrize("phase", ["before_publish", "after_publish", "after_move", "after_mapping", "foreign_output", "unmapped"])
def test_killed_save_recovers_only_its_own_publication(tmp_path, reviewed, monkeypatch, phase):
    preview, source, _output, mapping = reviewed
    if phase == "unmapped":
        preview = replace(preview, options=replace(preview.options, mapping_path=None))
    old_mapping = mapping.read_bytes()
    ready = tmp_path / "ready"
    destination = tmp_path / "saved"
    monkeypatch.setenv("SAVE_READY", str(ready))
    monkeypatch.setenv("SAVE_TARGET", str(destination))
    monkeypatch.setenv("SAVE_MAPPING", str(mapping))
    monkeypatch.setenv("SAVE_PHASE", "after_publish" if phase in ("foreign_output", "unmapped") else phase)
    monkeypatch.setattr(client, "_worker_command", lambda: [sys.executable, "-c", _KILL_BOUNDARY])
    job = client.BatchJob.start_save(preview, destination)
    job_dir = job._session.job.path
    try:
        deadline = time.monotonic() + 30
        while not ready.exists() and not job.done():
            assert time.monotonic() < deadline, "save worker did not reach the barrier"
            time.sleep(0.01)
        assert ready.exists()
        if phase == "foreign_output":
            (destination / "foreign.txt").write_bytes(b"foreign")
        job._process.kill()
        job._process.wait(timeout=15)
        code = {
            "foreign_output": "worker.cleanup_failed",
            "after_mapping": "save.commit_uncertain",
            "unmapped": "save.commit_uncertain",
        }.get(phase, "worker.crashed")
        with pytest.raises(BatchError, match=code):
            job.result(30)
        if phase == "foreign_output":
            assert (destination / "foreign.txt").read_bytes() == b"foreign"
            assert job_dir.exists() and staging.lock_path(job_dir).exists()
            # Remove only the test's own addition, then retry the journal.
            (destination / "foreign.txt").unlink()
            assert staging.sweep_stale() == 1
        assert not job_dir.exists()
        assert not staging.lock_path(job_dir).exists()
        assert not list(tmp_path.glob(f"{staging.PARTIAL_PREFIX}*"))
        assert source.read_bytes() == b"synthetic source"
        if phase == "unmapped":
            assert (destination / "hands_0.txt").read_bytes() == b"masked output"
            assert mapping.read_bytes() == old_mapping
        elif phase == "after_mapping":
            assert (destination / "hands_0.txt").read_bytes() == b"masked output"
            assert json.loads(mapping.read_bytes())["names"] == {"Synthetic": "alice"}
            assert mapping.read_bytes() != old_mapping
        else:
            assert not destination.exists()
            assert mapping.read_bytes() == old_mapping
    finally:
        job.close()


def test_completed_receipt_survives_a_later_mapping_update(tmp_path, reviewed):
    preview, _source, _output, mapping = reviewed
    first = client.BatchJob.start_save(preview, tmp_path / "first")
    try:
        # Deliberately delay collection of A until B has committed.
        assert first._process.wait(timeout=30) == 0
        second_preview = replace(preview, mapping={"names": {"Other": "bob"}})
        with client.BatchJob.start_save(second_preview, tmp_path / "second") as second:
            second.result(30)
        assert first.result(30) == preview.report
        assert json.loads(mapping.read_bytes())["names"] == {"Synthetic": "alice", "Other": "bob"}
        assert (tmp_path / "first" / "hands_0.txt").is_file()
        assert (tmp_path / "second" / "hands_0.txt").is_file()
    finally:
        first.close()


def test_interrupted_publication_blocks_later_mapping_until_recovered(tmp_path, reviewed, monkeypatch):
    preview, _source, _output, mapping = reviewed
    original = mapping.read_bytes()
    ready = tmp_path / "ready"
    monkeypatch.setenv("SAVE_READY", str(ready))
    monkeypatch.setenv("SAVE_TARGET", str(tmp_path / "first"))
    monkeypatch.setenv("SAVE_MAPPING", str(mapping))
    monkeypatch.setenv("SAVE_PHASE", "after_publish")
    with monkeypatch.context() as patched:
        patched.setattr(client, "_worker_command", lambda: [sys.executable, "-c", _KILL_BOUNDARY])
        first = client.BatchJob.start_save(preview, tmp_path / "first")
    try:
        deadline = time.monotonic() + 30
        while not ready.exists() and not first.done():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert ready.exists()
        first._process.kill()
        first._process.wait(timeout=15)
        with client.BatchJob.start_save(preview, tmp_path / "second") as second:
            with pytest.raises(BatchError, match="save.mapping_conflict"):
                second.result(30)
        with pytest.raises(BatchError, match="worker.crashed"):
            first.result(30)
        assert not (tmp_path / "first").exists()
        assert not (tmp_path / "second").exists()
        assert mapping.read_bytes() == original
        with client.BatchJob.start_save(preview, tmp_path / "second") as retry:
            retry.result(30)
    finally:
        first.close()


@pytest.mark.qt
def test_qt_finalization_failure_is_sanitized_and_announced(tmp_path, reviewed, qtbot, monkeypatch, caplog):
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    preview, _source, _output, _mapping = reviewed

    def broken(*_args, **_kwargs):
        raise RuntimeError("private marker")

    monkeypatch.setattr(client.Session, "finish", broken)
    job = QtBatchJob.start_save(preview, tmp_path / "saved")
    signals = []
    job.failed.connect(signals.append)
    try:
        qtbot.waitUntil(job.done, timeout=30_000)
        assert signals == ["save.commit_uncertain"]
        with pytest.raises(BatchError, match="save.commit_uncertain"):
            job.result()
        assert "private marker" not in caplog.text
        assert not job._session.job.path.exists()
    finally:
        job.close()


def test_windows_watchdog_exits_if_reaper_launch_fails(monkeypatch, caplog):
    from types import SimpleNamespace

    from fpdb_3_legacy.hh_batch import worker

    job = staging.create_job()
    exited = threading.Event()

    def failed(_job):
        raise ValueError("private marker")

    try:
        with monkeypatch.context() as patched:
            patched.setattr(worker, "sys", SimpleNamespace(platform="win32"))
            patched.setattr(worker.staging, "abandoned", lambda _job: True)
            patched.setattr(worker, "_schedule_reaper", failed)
            patched.setattr(worker.os, "_exit", lambda _code: exited.set())
            worker._watch_owner(job.path)
            assert exited.wait(10)
        assert "private marker" not in caplog.text
        assert job.path.exists()
    finally:
        job.release()


def test_noncanonical_stage_remains_private(tmp_path, reviewed):
    preview, source, _output, _mapping = reviewed
    stage = tmp_path / "noncanonical" / "stage"
    stage.mkdir(parents=True)
    staging.record_inputs(stage, [source])
    preview = replace(preview, staging_dir=stage, options=replace(preview.options, mapping_path=stage / "map.json"))
    with pytest.raises(BatchError, match="save.destination_unsafe"):
        staging.check_destination(preview, stage / "saved")
    with pytest.raises(BatchError, match="save.mapping_unsafe"):
        staging._mapping_target(preview, tmp_path / "saved")


def test_mapping_publication_does_not_require_hardlinks(tmp_path, monkeypatch):
    partial, destination = tmp_path / "partial", tmp_path / "output"
    destination.mkdir()
    (destination / "hand.txt").write_text("hand")
    private = tmp_path / "private"
    private.mkdir()
    temporary, mapping = private / "new.json", tmp_path / "mapping.json"
    temporary.write_text("new")
    mapping.write_text("old")
    previous = staging._stamp(mapping)
    identity, tree = staging._identity(destination), staging._tree(destination)

    def unsupported(*_args, **_kwargs):
        raise OSError("hard links unsupported")

    monkeypatch.setattr(staging.os, "link", unsupported)
    staging._install_mapping(temporary, mapping, previous, partial, destination, identity, tree)
    assert mapping.read_text() == "new"
    assert (private / "previous-private.json").read_text() == "old"


@pytest.mark.parametrize("occupant", ["file", "directory", "symlink"])
def test_mapping_race_withdraws_unchanged_output(tmp_path, monkeypatch, occupant):
    partial, destination = tmp_path / "partial", tmp_path / "output"
    destination.mkdir()
    (destination / "hand.txt").write_text("hand")
    temporary, mapping = tmp_path / "new.json", tmp_path / "mapping.json"
    temporary.write_text("new")
    original = staging._publish_directory

    def race(source, target):
        if source == temporary and target == mapping:
            if occupant == "file":
                mapping.write_text("other")
            elif occupant == "directory":
                mapping.mkdir()
            else:
                mapping.symlink_to(tmp_path / "missing")
        return original(source, target)

    monkeypatch.setattr(staging, "_publish_directory", race)
    with pytest.raises(BatchError, match="save.mapping_conflict"):
        staging._install_mapping(temporary, mapping, None, partial, destination,
                                 staging._identity(destination), staging._tree(destination))
    assert not destination.exists()
    assert (partial / "hand.txt").read_text() == "hand"
    assert os.path.lexists(mapping)


def test_withdrawal_preserves_a_concurrent_edit(tmp_path, monkeypatch):
    destination, partial = tmp_path / "output", tmp_path / "partial"
    destination.mkdir()
    (destination / "hand.txt").write_text("original")
    identity, tree = staging._identity(destination), staging._tree(destination)
    original = staging._publish_directory

    def race(source, target):
        original(source, target)
        if source == destination:
            (target / "new.txt").write_text("concurrent")

    monkeypatch.setattr(staging, "_publish_directory", race)
    with pytest.raises(BatchError, match="save.rollback_failed"):
        staging._withdraw_publication(destination, partial, identity, tree)
    assert (destination / "new.txt").read_text() == "concurrent"
    assert not partial.exists()


def test_restore_resumes_after_legacy_link_interruption(tmp_path):
    backup, mapping = tmp_path / "backup", tmp_path / "mapping"
    backup.write_text("old")
    previous = staging._stamp(backup)
    os.link(backup, mapping)
    assert staging._restore_displaced_mapping(
        {"mapping_backup": str(backup), "mapping": str(mapping), "mapping_old": previous}
    )
    assert mapping.read_text() == "old"
    assert not backup.exists()


def test_restore_preserves_changed_linked_mapping(tmp_path):
    backup, mapping = tmp_path / "backup", tmp_path / "mapping"
    backup.write_text("old")
    previous = staging._stamp(backup)
    os.link(backup, mapping)
    mapping.write_text("changed by another writer")
    with pytest.raises(ValueError, match="restored mapping changed"):
        staging._restore_displaced_mapping(
            {"mapping_backup": str(backup), "mapping": str(mapping), "mapping_old": previous}
        )
    assert backup.read_text() == mapping.read_text() == "changed by another writer"


def test_restore_rejects_modified_displaced_mapping(tmp_path):
    backup, mapping = tmp_path / "backup", tmp_path / "mapping"
    backup.write_text("original")
    previous = staging._stamp(backup)
    backup.write_text("modified by another writer")
    with pytest.raises(ValueError, match="displaced mapping changed"):
        staging._restore_displaced_mapping(
            {"mapping_backup": str(backup), "mapping": str(mapping), "mapping_old": previous}
        )
    assert backup.read_text() == "modified by another writer"
    assert not mapping.exists()


def test_recovery_keeps_edits_to_an_already_withdrawn_output(tmp_path):
    stage = tmp_path / "stage"
    stage.mkdir()
    partial = tmp_path / (staging.PARTIAL_PREFIX + "withdrawn")
    partial.mkdir()
    hand = partial / "hand.txt"
    hand.write_text("original")
    destination = tmp_path / "saved"
    mapping = tmp_path / "mapping.json"
    private = tmp_path / "private"
    private.mkdir()
    temporary = private / "new.json"
    temporary.write_text("new")
    staging._begin_transaction(stage, partial, destination, mapping, temporary, None)
    hand.write_text("concurrent edit")
    assert not staging._recover_transaction(stage)
    assert hand.read_text() == "concurrent edit"
    assert (stage / staging._TRANSACTION).exists()
