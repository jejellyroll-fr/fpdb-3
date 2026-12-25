"""Batch boundaries that must remain local to each job."""

import hashlib
import json
import os
from pathlib import Path

import pytest

from fpdb_3_legacy.hh_batch import client, engine, protocol, staging, worker
from fpdb_3_legacy.hh_batch.contracts import BatchOptions, BatchReport, PreviewResult, Profile


def test_runs_do_not_share_mapping_state(tmp_path):
    a = engine._Run(BatchOptions(), (), tmp_path / "a", tmp_path / "a-out", None, None)
    b = engine._Run(BatchOptions(), (), tmp_path / "b", tmp_path / "b-out", None, None)
    a.mapping["names"] = {"SyntheticAlice": "Hero"}
    assert b.mapping == {}
    b.mapping["names"] = {"SyntheticAlice": "alice"}
    assert a.mapping["names"]["SyntheticAlice"] == "Hero"


def test_worker_environment_is_private_and_does_not_change_parent(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setenv("FPDB_DATA_DIR", "synthetic-parent")
    job = staging.create_job()
    try:
        environment = client._worker_environment(job)
        assert Path(environment["FPDB_DATA_DIR"]) == job.data
        assert all(Path(environment[key]) == job.tmp for key in ("TMPDIR", "TEMP", "TMP"))
        assert os.environ["FPDB_DATA_DIR"] == "synthetic-parent"
    finally:
        job.release()


def test_preparing_a_job_does_not_scan_or_read_sources_in_the_parent(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    source = tmp_path / "selected.txt"
    source.write_text("synthetic", encoding="utf-8")
    read_bytes = Path.read_bytes

    def guarded_read(path):
        assert path != source
        return read_bytes(path)

    def unexpected_scan(*args, **kwargs):
        pytest.fail("the parent scanned the selection")

    monkeypatch.setattr(Path, "read_bytes", guarded_read)
    monkeypatch.setattr("fpdb_3_legacy.hh_batch.inventory.collect_inputs", unexpected_scan)
    session = client.Session.preview([source], BatchOptions())
    try:
        assert session.request
    finally:
        session.release()


def test_valid_json_with_an_altered_digest_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    session = client.Session(staging.create_job())
    try:
        preview = PreviewResult(BatchReport(Profile.CONTRIBUTOR))
        original = json.dumps(worker.preview_to_json(preview)).encode("ascii")
        altered = original + b" "
        assert json.loads(altered) == json.loads(original)
        (session.job.path / worker.RESULT).write_bytes(altered)
        session.feed(protocol.encode(session.job.path.name, "completed", digest=hashlib.sha256(original).hexdigest()))
        session.finish(0)
        assert session.error is not None
        assert session.error.code == "worker.bad_result"
    finally:
        session.release()


def test_trailing_incomplete_message_after_completion_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    session = client.Session(staging.create_job())
    try:
        data = json.dumps(worker.preview_to_json(PreviewResult(BatchReport(Profile.CONTRIBUTOR)))).encode("ascii")
        (session.job.path / worker.RESULT).write_bytes(data)
        final = protocol.encode(session.job.path.name, "completed", digest=hashlib.sha256(data).hexdigest())
        session.feed(final + b'{"type":')
        session.finish(0)
        assert session.error is not None
        assert session.error.code == "worker.protocol"
    finally:
        session.release()


@pytest.mark.parametrize(
    ("code", "params"),
    [
        ("worker.cleanup_failed", {}),
        ("save.rollback_failed", {}),
        ("save.commit_uncertain", {}),
        ("privacy.unsupported_encoding", {}),
        ("package.window_not_consecutive", {"file": 1, "case": "M02"}),
        ("package.revalidation_failed", {"file": 1, "hand": 2}),
        ("package.descriptor_rejected", {"field": "room"}),
    ],
)
def test_known_failure_status_preserves_only_contract_fields(code, params):
    message = protocol.encode("job", "failed", code=code, params=params)
    assert protocol.decode(message, "job")["params"] == params


@pytest.mark.parametrize(
    ("code", "params"),
    [
        ("package.window_not_consecutive", {"file": 1, "case": "SYNTH_SECRET"}),
        ("package.descriptor_rejected", {"field": "SYNTH_SECRET"}),
        ("package.revalidation_failed", {"file": "SYNTH_SECRET"}),
        ("save.source_changed", {"file": 1}),
    ],
)
def test_failure_status_rejects_private_or_misplaced_fields(code, params):
    with pytest.raises(protocol.ProtocolError):
        protocol.decode(protocol.encode("job", "failed", code=code, params=params), "job")
