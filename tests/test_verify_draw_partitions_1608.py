"""Regression checks for the published partition evidence verifier."""

import json
from pathlib import Path

import pytest

from tools.verify_draw_partitions import verify

ROOT = Path(__file__).resolve().parents[1] / "docs/benchmarks/draw-1608"
RAW = ROOT / "sqlite-100k-partitions.jsonl"
SUMMARY = ROOT / "sqlite-100k-partitions-summary.json"


def test_published_partition_evidence():
    result = verify(RAW, SUMMARY)
    assert result["hands"] == 100000
    assert result["partitions"] == 782


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ("duplicate", "noncontiguous partition"),
        ("identity", "partition identity mismatch"),
        ("reference", "reference digest mismatch"),
        ("distribution", "invalid distribution"),
        ("provenance", "fixture provenance mismatch"),
        ("missing_summary", "summary mismatch"),
    ],
)
def test_mutated_partition_evidence_is_rejected(tmp_path, mutation, message):
    rows = [json.loads(line) for line in RAW.read_text(encoding="utf-8").splitlines()]
    if mutation == "duplicate":
        rows.insert(1, rows[0])
    elif mutation == "identity":
        rows[0]["identity_sha256"] = "0" * 64
    elif mutation == "reference":
        rows[0]["reference_digest"] = "0" * 64
    elif mutation == "distribution":
        rows[0]["manifest"]["distribution"]["variant"]["badugi"] = -1
    elif mutation == "provenance":
        rows[1]["manifest"]["fixture_sha256"]["badugi.txt"] = "0" * 64
    else:
        rows.pop()
    raw = tmp_path / "samples.jsonl"
    raw.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        verify(raw, SUMMARY)


def test_published_summary_statistics_are_checked(tmp_path):
    summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
    summary["metrics_128_hand_partitions"]["summary_ms"]["p95"] += 1
    path = tmp_path / "summary.json"
    path.write_text(json.dumps(summary), encoding="utf-8")
    with pytest.raises(ValueError, match="summary_ms summary mismatch"):
        verify(RAW, path)


def test_raw_checksum_detects_byte_changes(tmp_path):
    raw = tmp_path / "samples.jsonl"
    raw.write_bytes(RAW.read_bytes().replace(b"\n", b" \n", 1))
    with pytest.raises(ValueError, match="raw checksum mismatch"):
        verify(raw, SUMMARY)
