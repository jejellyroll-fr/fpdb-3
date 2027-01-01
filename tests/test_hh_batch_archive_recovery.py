"""Recover both private archive copies after interruption during publication."""

import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from fpdb_3_legacy.hh_batch import staging

ROOT = Path(__file__).resolve().parents[1]

# Exercise the real client publication path in a process that can die without
# running finally blocks. The archive is synthetic and contains no source data.
SCRIPT = r"""
import hashlib, json, os, sys, zipfile
from pathlib import Path
from fpdb_3_legacy.hh_batch import client, staging, worker
from fpdb_3_legacy.hh_batch.contracts import PackageResult

target = Path(sys.argv[1])
boundary = sys.argv[2]
job = staging.create_job()
session = client.Session(job)
session._archive = target
directory = staging.make_partial_dir(job.stage, target)
archive = directory / "worker.zip"
with zipfile.ZipFile(archive, "w") as stream:
    stream.writestr("history-0001.txt", "synthetic reviewed history")
session._partial_archive = archive
digest = hashlib.sha256(archive.read_bytes()).hexdigest()
data = json.dumps(worker.package_to_json(PackageResult(target, archive_sha256=digest))).encode()
print(job.path, directory, digest, sep="\n", flush=True)
publish = staging.publish_file
def interrupted(source, destination):
    if boundary == "before_publish":
        os._exit(77)
    publish(source, destination)
    if boundary == "after_publish":
        os._exit(77)
staging.publish_file = interrupted
session._collect_archive(data)
session.release()
"""


@pytest.mark.parametrize("boundary", ["before_publish", "after_publish"])
def test_killed_archive_publisher_reclaims_both_copies(tmp_path, boundary, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    destination = tmp_path / "handoff.zip"
    keep = tmp_path / "unrelated.txt"
    keep.write_bytes(b"keep")
    result = subprocess.run(  # nosec B603  # nosemgrep - fixed Python script, no shell
        [sys.executable, "-c", SCRIPT, str(destination), boundary],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 77, result.stderr
    job_name, partial_name, worker_digest = result.stdout.splitlines()
    job, partial = Path(job_name), Path(partial_name)
    assert job.exists() and partial.exists()
    assert len(list(tmp_path.glob(staging.PARTIAL_PREFIX + "partial-*"))) == 2
    if boundary == "after_publish":
        with zipfile.ZipFile(destination) as archive:
            assert archive.read("history-0001.txt") == b"synthetic reviewed history"
        assert hashlib.sha256(destination.read_bytes()).hexdigest() == worker_digest
    else:
        assert not destination.exists()
    staging.sweep_stale()
    assert not job.exists() and not staging.lock_path(job).exists()
    assert not list(tmp_path.glob(staging.PARTIAL_PREFIX + "partial-*"))
    assert keep.read_bytes() == b"keep"
    if boundary == "after_publish":
        assert hashlib.sha256(destination.read_bytes()).hexdigest() == worker_digest
    else:
        retry = subprocess.run(  # nosec B603  # nosemgrep - fixed Python script, no shell
            [sys.executable, "-c", SCRIPT, str(destination), "complete"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert retry.returncode == 0, retry.stderr
        with zipfile.ZipFile(destination) as archive:
            assert archive.read("history-0001.txt") == b"synthetic reviewed history"
