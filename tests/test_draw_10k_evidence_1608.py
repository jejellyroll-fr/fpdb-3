"""Reconcile the published 10,000-hand bounded SQLite measurement."""

import hashlib
import json
import statistics
from pathlib import Path

from tools.draw_benchmark_population import expected_identity, manifest_digest


def test_published_10k_bounded_samples_reconcile():
    path = Path(__file__).resolve().parents[1] / "docs/benchmarks/draw-1608/sqlite-10k-bounded-cold-20.jsonl"
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "6786d8fb3658f1283abccfa5dd831830afb08c0f783c697c53f56f9e9979f43b"
    record = json.loads(raw)
    assert record["manifest"]["hands"] == 10000 and record["manifest"]["seed"] == 920
    assert record["manifest_sha256"] == manifest_digest(record["manifest"])
    identity = record["persisted_identity"]
    assert (identity["hands"], identity["sha256"]) == expected_identity(0, 10000)
    assert record["runs"] == 20 and record["warmups"] == 1 and record["cache"] == "cold"
    assert set(record["samples"]) == set(record["medians"]) == set(record["p95_ms"]) == {"bounded/automatic"}
    samples = record["samples"]["bounded/automatic"]
    assert len(samples) == 20 and len({sample["digest"] for sample in samples}) == 1
    for metric in ("summary_ms", "first_page_ms", "enumeration_ms", "cpu_ms"):
        values = sorted(sample[metric] for sample in samples)
        assert record["medians"]["bounded/automatic"][metric] == statistics.median(values)
        assert record["p95_ms"]["bounded/automatic"][metric] == values[18]
    assert all(sample["instrumentation"]["peak_buffered_hands"] <= 128 for sample in samples)
    assert record["isolated_peak_rss_bytes"]["bounded/automatic"] > 0
    assert all(value >= 0 for value in record["stages_ms"].values())
