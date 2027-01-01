"""Checks for resuming a partial Draw benchmark."""

import hashlib

import pytest

from tools.draw_benchmark_population import expected_identity
from tools.resume_draw_partitions import PartitionChain


def partition(start, count, seed=920):
    _, digest = expected_identity(start, count)
    return {
        "type": "partition",
        "start": start,
        "count": count,
        "identity_sha256": digest,
        "manifest": {"start": start, "hands": count, "seed": seed},
        "reference_digest": "report",
        "bounded": {"digest": "report"},
    }


def test_resume_reconciles_final_short_partition():
    chain = PartitionChain(5, 3, 920)
    first, last = partition(0, 3), partition(3, 2)
    chain.accept(first)
    chain.accept(last)
    expected = hashlib.sha256(
        bytes.fromhex(first["identity_sha256"]) + bytes.fromhex(last["identity_sha256"])
    ).hexdigest()
    assert chain.total == 5
    assert chain.digest.hexdigest() == expected
    with pytest.raises(ValueError, match="too many"):
        chain.accept(last)


@pytest.mark.parametrize("change", ["duplicate", "identity", "seed", "reference"])
def test_resume_rejects_invalid_prefix(change):
    chain = PartitionChain(6, 3, 920)
    first = partition(0, 3)
    chain.accept(first)
    row = partition(3, 3)
    if change == "duplicate":
        row = first
    elif change == "identity":
        row["identity_sha256"] = "0" * 64
    elif change == "seed":
        row["manifest"]["seed"] = 1
    else:
        row["reference_digest"] = None
    with pytest.raises(ValueError, match="invalid partition"):
        chain.accept(row)
    assert chain.total == 3


def test_resume_writes_reconciled_summary(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    from tools import resume_draw_partitions as resume

    partial = tmp_path / "partial.jsonl"
    partial.write_text(json.dumps(partition(0, 3)) + "\n")
    output = tmp_path / "complete.jsonl"
    revision = {"sha": "source", "dirty": False}
    monkeypatch.setattr(resume, "checkout_revision", lambda: revision)
    monkeypatch.setattr(resume, "wait_for_capacity", lambda *_args: None)
    monkeypatch.setattr(resume, "run_worker", lambda start, count, *_args: partition(start, count))
    args = SimpleNamespace(
        partial=partial, output=output, hands=5, partition_size=3, seed=920, reserve_mib=1024, wait_seconds=0
    )
    resume.resume(args, revision)
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert [row["count"] for row in rows[:-1]] == [3, 2]
    assert rows[-1]["hands"] == 5
    assert rows[-1]["revision"] == revision


def test_resume_accepts_legacy_zero_start_manifest():
    chain = PartitionChain(6, 3, 920)
    first = partition(0, 3)
    del first["manifest"]["start"]
    chain.accept(first)
    second = partition(3, 3)
    del second["manifest"]["start"]
    with pytest.raises(ValueError, match="invalid partition"):
        chain.accept(second)
