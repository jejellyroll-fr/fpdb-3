"""Regression checks for the published partition evidence verifier."""

import hashlib
import json
import statistics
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


@pytest.fixture(scope="module")
def repeated_evidence(tmp_path_factory):
    directory = tmp_path_factory.mktemp("draw-repetitions")
    rows = [json.loads(line) for line in RAW.read_text(encoding="utf-8").splitlines()]
    published = json.loads(SUMMARY.read_text(encoding="utf-8"))
    metrics = ("summary_ms", "first_page_ms", "enumeration_ms", "cpu_ms")
    sums = [{metric: 0.0 for metric in metrics} for _ in range(20)]
    for row in rows[:-1]:
        row["timing_samples"] = [
            {metric: row["bounded"][metric] + index for metric in metrics} for index in range(20)
        ]
        for index, sample in enumerate(row["timing_samples"]):
            for metric in metrics:
                sums[index][metric] += sample[metric]
    fields = {
        "runs": 20,
        "warmups": 1,
        "partition_time_sums_ms": sums,
        "partition_sum_medians_ms": {metric: statistics.median(s[metric] for s in sums) for metric in metrics},
        "partition_sum_p95_ms": {metric: sorted(s[metric] for s in sums)[18] for metric in metrics},
        "p95_label": "nearest rank",
    }
    rows[-1].update(fields)
    published["summary"] = rows[-1]
    return directory, rows, published


def write_repeated_evidence(directory, rows, published):
    raw = directory / "samples.jsonl"
    summary = directory / "summary.json"
    raw.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    published["raw_sha256"] = hashlib.sha256(raw.read_bytes()).hexdigest()
    summary.write_text(json.dumps(published), encoding="utf-8")
    return raw, summary


@pytest.mark.parametrize("mutation", ["valid", "second-sample", "p95"])
def test_repeated_timing_is_independently_verified(repeated_evidence, tmp_path, mutation):
    import copy

    _, original, original_published = repeated_evidence
    rows, published = copy.deepcopy((original, original_published))
    if mutation == "second-sample":
        rows[0]["timing_samples"][1]["summary_ms"] += 1000
    if mutation == "p95":
        rows[-1]["partition_sum_p95_ms"]["summary_ms"] += 1000
    published["summary"] = rows[-1]
    raw, summary = write_repeated_evidence(tmp_path, rows, published)
    if mutation == "valid":
        assert verify(raw, summary)["partitions"] == 782
        assert rows[-1]["partition_sum_p95_ms"]["summary_ms"] < max(
            row["summary_ms"] for row in rows[-1]["partition_time_sums_ms"]
        )
    else:
        with pytest.raises(ValueError):
            verify(raw, summary)


@pytest.mark.parametrize("value", [-1, True, float("nan"), float("inf"), None])
def test_invalid_repeated_timing_values_are_rejected(repeated_evidence, tmp_path, value):
    import copy

    _, original, original_published = repeated_evidence
    rows, published = copy.deepcopy((original, original_published))
    rows[0]["timing_samples"][1]["cpu_ms"] = value
    raw, summary = write_repeated_evidence(tmp_path, rows, published)
    with pytest.raises(ValueError):
        verify(raw, summary)


def test_partial_repetition_is_rejected(repeated_evidence, tmp_path):
    import copy

    _, original, original_published = repeated_evidence
    rows, published = copy.deepcopy((original, original_published))
    del rows[0]["timing_samples"][1]["cpu_ms"]
    raw, summary = write_repeated_evidence(tmp_path, rows, published)
    with pytest.raises(ValueError):
        verify(raw, summary)
