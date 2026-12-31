"""Wave 3 process and staging regressions. All data and directories are synthetic."""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from fpdb_3_legacy.hh_batch import client, staging
from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, PreviewResult

pytestmark = pytest.mark.usefixtures("private_temp")


@pytest.fixture
def private_temp(tmp_path, monkeypatch):
    root = tmp_path / "private temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    for key in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(key, str(root))
    monkeypatch.setenv("FPDB_DATA_DIR", str(root / "data"))
    return root


def _until(predicate, *, timeout=60):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("timed out waiting for lifecycle checkpoint")
        time.sleep(0.01)


def _running(pid):
    """Check a child PID without sending a Windows console control event."""
    if sys.platform == "win32":
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            if ctypes.get_last_error() == 87:  # ERROR_INVALID_PARAMETER
                return False
            raise OSError("cannot inspect test process")
        try:
            return kernel.WaitForSingleObject(handle, 0) == 258  # WAIT_TIMEOUT
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A Linux orphan may be a zombie until the container's init reaps it.
    proc = Path(f"/proc/{pid}/stat")
    try:
        if proc.exists() and proc.read_text().rsplit(")", 1)[1].split()[0] == "Z":
            return False
    except FileNotFoundError:
        return False
    return True


_OWNER = """
import json, sys, time
from pathlib import Path
from fpdb_3_legacy.hh_batch import client
from fpdb_3_legacy.hh_batch.contracts import BatchOptions
client._worker_command = lambda: [sys.executable, "-m", "tests.helpers.hh_isolation_double"]
job = client.BatchJob.start_preview([Path(sys.argv[1])], BatchOptions())
deadline = time.monotonic() + 50
while not job.poll():
    if job.done() or time.monotonic() > deadline:
        raise SystemExit(2)
    time.sleep(0.01)
signal = Path(sys.argv[2])
tmp = signal.with_suffix(".tmp")
tmp.write_text(json.dumps([str(job._session.job.path), job._process.pid]), encoding="utf-8")
tmp.replace(signal)
sys.stdin.buffer.read()
"""


@pytest.mark.parametrize("iteration", range(20 if sys.platform == "win32" else 1))
def test_w01_owner_killed_worker_exits_and_cleans_without_sweep(tmp_path, iteration):
    _exercise_owner_kill(tmp_path, iteration, _OWNER)


def _exercise_owner_kill(tmp_path, iteration, owner_code, *, held=False):
    # The worker is real, with only the engine replaced by the hanging test double.
    source = tmp_path / "input.txt"
    source.write_text("synthetic", encoding="utf-8")
    signal = tmp_path / f"ready {iteration}.json"
    destination = tmp_path / "published"
    owner = subprocess.Popen(  # nosemgrep  # pylint: disable=consider-using-with
        [sys.executable, "-c", owner_code, str(source), str(signal)],
        cwd=staging.REPO,
        env={**os.environ, "HH_DOUBLE": "hang", "PYTHONPATH": str(staging.REPO)},
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _until(lambda: signal.exists() or owner.poll() is not None)
        assert signal.exists(), "owner exited before worker handshake"
        path, pid = json.loads(signal.read_text(encoding="utf-8"))
        job_dir = Path(path)
        lock = staging.lock_path(job_dir)
        assert _running(pid) and job_dir.is_dir() and lock.exists()
        if held:
            assert (job_dir / "tmp" / "held.txt").is_file()
        owner.kill()
        owner.wait(timeout=15)
        # Assert each outcome before any sweep or fixture cleanup.
        _until(lambda: not _running(pid))
        _until(lambda: not job_dir.exists())
        _until(lambda: not lock.exists())
        assert not destination.exists()
        assert source.read_text(encoding="utf-8") == "synthetic"
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=15)
        if owner.stdin:
            owner.stdin.close()


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows open-file sharing semantics")
def test_w01_windows_orphan_reaper_waits_for_open_worker_handle(tmp_path, monkeypatch):
    worker_code = """
import time
from fpdb_3_legacy.hh_batch import worker
from fpdb_3_legacy.hh_batch.contracts import Progress
def run(job_dir, request, progress, cancelled):
    path = job_dir / 'tmp' / 'held.txt'
    path.write_text('synthetic', encoding='utf-8')
    with path.open('rb'):
        progress(Progress('scan', 0, 1))
        time.sleep(600)
worker._run = run
raise SystemExit(worker.main())
"""
    monkeypatch.setenv("HH_HOLD_WORKER", worker_code)
    owner_code = "import os\n" + _OWNER.replace(
        '[sys.executable, "-m", "tests.helpers.hh_isolation_double"]',
        '[sys.executable, "-c", os.environ["HH_HOLD_WORKER"]]',
    )
    _exercise_owner_kill(tmp_path, 0, owner_code, held=True)


def test_w09_active_jobs_are_never_discarded():
    first, second = staging.create_job(), staging.create_job()
    try:
        staging.discard(first.path)
        assert first.path.is_dir() and staging.lock_path(first.path).exists()
        assert staging.sweep_stale() == 0
        assert second.path.is_dir() and staging.lock_path(second.path).exists()
    finally:
        first.release()
        second.release()
    assert not staging.lock_path(first.path).exists()
    assert not staging.lock_path(second.path).exists()


def test_w05_w06_w08_w11_failed_cleanup_is_reported_and_retried(monkeypatch):
    job = staging.create_job()
    # Simulate the OS closing the owner's handle after an abrupt exit.
    assert job._handle is not None
    os.close(job._handle)
    job._handle = None
    remove = staging.shutil.rmtree

    def denied(path, *args, **kwargs):
        if Path(path) == job.path:
            if kwargs.get("ignore_errors"):
                return None
            raise PermissionError("synthetic lock")
        return remove(path, *args, **kwargs)

    with monkeypatch.context() as broken:
        broken.setattr(staging.shutil, "rmtree", denied)
        with pytest.raises(BatchError, match="worker.cleanup_failed"):
            staging.sweep_stale()
        assert job.path.exists() and staging.lock_path(job.path).exists()
    assert staging.sweep_stale() == 1
    assert not job.path.exists() and not staging.lock_path(job.path).exists()


@pytest.mark.parametrize("transport", ["subprocess", pytest.param("qt", marks=pytest.mark.qt)])
def test_w03_worker_cwd_is_outside_its_job(tmp_path, monkeypatch, request, transport):
    marker = tmp_path / "cwd.json"
    code = "import os; from pathlib import Path; Path(os.environ['CWD_MARKER']).write_text(os.getcwd())"
    monkeypatch.setenv("CWD_MARKER", str(marker))
    monkeypatch.setattr(client, "_worker_command", lambda: [sys.executable, "-c", code])
    source = tmp_path / "source.txt"
    source.write_text("synthetic", encoding="utf-8")
    if transport == "qt":
        pytest.importorskip("PySide6.QtCore")
        from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

        app = request.getfixturevalue("qapp")
        job = QtBatchJob.start_preview([source], BatchOptions())

        def done():
            app.processEvents()
            return job.done()
    else:
        job = client.BatchJob.start_preview([source], BatchOptions())
        done = job.done
    job_dir = job._session.job.path
    try:
        _until(done)
        assert Path(marker.read_text(encoding="utf-8")).resolve() == job_dir.parent.resolve()
    finally:
        job.close()


def _double(monkeypatch, mode):
    monkeypatch.setattr(client, "_worker_command", lambda: [sys.executable, "-m", "tests.helpers.hh_isolation_double"])
    monkeypatch.setenv("HH_DOUBLE", mode)


def _started(job):
    events = []

    def progressed():
        events.extend(job.poll())
        return bool(events) or job.done()

    _until(progressed)
    assert events, "worker exited before reaching its barrier"


def test_w02_killed_worker_is_reaped_without_publication(tmp_path, monkeypatch):
    _double(monkeypatch, "hang")
    source = tmp_path / "source.txt"
    source.write_text("synthetic", encoding="utf-8")
    job = client.BatchJob.start_preview([source], BatchOptions())
    directory = job._session.job.path
    try:
        _started(job)
        process = job._process
        assert _running(process.pid)
        process.kill()
        process.wait(timeout=15)
        _until(job.done)
        assert not _running(process.pid)
        assert not directory.exists()
        assert not staging.lock_path(directory).exists()
        assert not (tmp_path / "published").exists()
        with pytest.raises(BatchError, match="worker.crashed"):
            job.result()
    finally:
        job.close()
    assert source.read_text(encoding="utf-8") == "synthetic"


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows file sharing semantics")
def test_w04_open_file_blocks_purge_until_handle_is_closed():
    job = staging.create_job()
    path = job.tmp / "held.txt"
    path.write_text("synthetic", encoding="utf-8")
    with path.open("rb"):
        with pytest.raises(BatchError, match="worker.cleanup_failed"):
            job.release()
        assert job.path.exists() and staging.lock_path(job.path).exists()
        with pytest.raises(BatchError, match="worker.cleanup_failed"):
            staging.sweep_stale()
    assert staging.sweep_stale() == 1
    assert not job.path.exists() and not staging.lock_path(job.path).exists()


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows current-directory locking")
def test_w03_windows_current_directory_lock_is_real(tmp_path):
    job = staging.create_job()
    ready = tmp_path / "ready"
    child = subprocess.Popen(  # nosemgrep  # pylint: disable=consider-using-with
        [
            sys.executable,
            "-c",
            "import pathlib,sys; pathlib.Path(sys.argv[1]).touch(); sys.stdin.buffer.read()",
            str(ready),
        ],
        cwd=job.path,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _until(ready.exists)
        with pytest.raises(BatchError, match="worker.cleanup_failed"):
            job.release()
        assert job.path.exists() and staging.lock_path(job.path).exists()
    finally:
        if child.stdin:
            child.stdin.close()
        child.wait(timeout=15)
    assert staging.sweep_stale() == 1
    assert not job.path.exists() and not staging.lock_path(job.path).exists()


def test_w07_w10_releasing_one_job_preserves_the_other():
    first, second = staging.create_job(), staging.create_job()
    first.release()
    try:
        assert not first.path.exists() and not staging.lock_path(first.path).exists()
        assert second.path.exists() and staging.lock_path(second.path).exists()
        assert staging.sweep_stale() == 0
    finally:
        second.release()
    assert not second.path.exists() and not staging.lock_path(second.path).exists()


def test_w12_cancel_then_retry_has_fresh_state(tmp_path, monkeypatch):
    _double(monkeypatch, "hang")
    monkeypatch.setattr(client, "CANCEL_GRACE_SECONDS", 0.1)
    source = tmp_path / "source.txt"
    source.write_text("synthetic", encoding="utf-8")
    job = client.BatchJob.start_preview([source], BatchOptions())
    directory = job._session.job.path
    try:
        _started(job)
        job.cancel()
        _until(job.done)
        with pytest.raises(BatchError, match="worker.cancelled"):
            job.result()
        assert not directory.exists() and not staging.lock_path(directory).exists()
    finally:
        job.close()
    monkeypatch.setenv("HH_DOUBLE", "ok")
    with client.BatchJob.start_preview([source], BatchOptions()) as retry:
        result = retry.result(30)
        assert isinstance(result, PreviewResult) and result.report.ready
        assert retry._session.job.path != directory
    assert source.read_text(encoding="utf-8") == "synthetic"


def test_publish_file_works_without_hardlinks(tmp_path, monkeypatch):
    source, destination = tmp_path / "private.zip", tmp_path / "out.zip"
    source.write_bytes(b"complete")
    monkeypatch.setattr(staging.os, "link", lambda *_args: (_ for _ in ()).throw(OSError("unsupported")))
    staging.publish_file(source, destination)
    assert destination.read_bytes() == b"complete"
    assert not source.exists()


def test_publish_file_never_creates_a_placeholder_when_rename_is_unavailable(tmp_path, monkeypatch):
    source, destination = tmp_path / "private.zip", tmp_path / "out.zip"
    source.write_bytes(b"complete")
    monkeypatch.setattr(staging, "_publish_directory", lambda *_args: (_ for _ in ()).throw(OSError("unsupported")))
    with pytest.raises(BatchError, match="save.write_failed"):
        staging.publish_file(source, destination)
    assert source.read_bytes() == b"complete"
    assert not destination.exists()


@pytest.mark.parametrize("occupant", ["file", "directory", "symlink"])
def test_publish_file_preserves_concurrent_destination(tmp_path, occupant):
    source, destination = tmp_path / "private.zip", tmp_path / "out.zip"
    source.write_bytes(b"complete")
    if occupant == "file":
        destination.write_bytes(b"foreign")
    elif occupant == "directory":
        destination.mkdir()
    else:
        try:
            destination.symlink_to(tmp_path / "missing")
        except OSError:
            pytest.skip("Symlink creation unavailable")
    with pytest.raises(BatchError, match="save.destination_exists"):
        staging.publish_file(source, destination)
    assert source.read_bytes() == b"complete"
    if occupant == "file":
        assert destination.read_bytes() == b"foreign"
    elif occupant == "directory":
        assert destination.is_dir()
    else:
        assert destination.is_symlink()
