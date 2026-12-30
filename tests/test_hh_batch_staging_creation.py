"""A failed batch startup must release its resources without touching other jobs."""

import os
from pathlib import Path

import pytest

from fpdb_3_legacy.hh_batch import staging
from fpdb_3_legacy.hh_batch.contracts import BatchError


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / "private"
    root.mkdir()
    monkeypatch.setattr(staging, "staging_root", lambda: root)
    monkeypatch.setattr(staging.secrets, "token_hex", lambda _size: "0123456789abcdef")
    return root


@pytest.mark.parametrize("failed_directory", ["stage", "data", "tmp"])
def test_partial_creation_is_cleaned_and_retry_succeeds(root, monkeypatch, failed_directory):
    mkdir = Path.mkdir

    def fail_once(path, *args, **kwargs):
        if path.name == failed_directory:
            raise OSError("simulated full disk")
        return mkdir(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", fail_once)
        with pytest.raises(BatchError, match="worker.staging_unavailable"):
            staging.create_job()
    assert {p.name for p in root.iterdir()} == {".guard"}
    job = staging.create_job()
    assert job.stage.is_dir() and job.data.is_dir() and job.tmp.is_dir()
    job.release()
    assert {p.name for p in root.iterdir()} == {".guard"}


def test_lock_failure_closes_handle_and_removes_new_lock(root, monkeypatch):
    lock = staging._lock
    handles = []

    def fail_job_lock(handle, *, blocking):
        handles.append(handle)
        if len(handles) == 2:
            raise OSError("simulated lock failure")
        return lock(handle, blocking=blocking)

    with monkeypatch.context() as patch:
        patch.setattr(staging, "_lock", fail_job_lock)
        with pytest.raises(BatchError, match="worker.staging_unavailable"):
            staging.create_job()
    with pytest.raises(OSError):
        os.fstat(handles[-1])
    assert {p.name for p in root.iterdir()} == {".guard"}


def test_existing_directory_is_preserved_on_name_collision(root, monkeypatch):
    existing = root / "job-0123456789abcdef"
    existing.mkdir()
    marker = existing / "keep.txt"
    marker.write_text("existing", encoding="utf-8")
    # Treat this directory as active during the initial sweep.
    monkeypatch.setattr(staging, "_sweep", lambda _root: 0)
    with pytest.raises(BatchError, match="worker.staging_unavailable"):
        staging.create_job()
    assert marker.read_text(encoding="utf-8") == "existing"
    assert not staging.lock_path(existing).exists()
