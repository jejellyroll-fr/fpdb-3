"""Check the published 1,000-hand paired benchmark evidence."""

import hashlib
import json
import statistics
from pathlib import Path

from tools.draw_benchmark_population import expected_identity, manifest_digest


def test_published_1k_paired_samples_reconcile():
    path = Path(__file__).resolve().parents[1] / "docs/benchmarks/draw-1608/sqlite-1k-paired-cold-20.jsonl"
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "785fb939ba293352628159cce247610c31cae3d1a8bfd79691e0f3db1cbb5a94"
    record = json.loads(raw)
    assert record["manifest"]["hands"] == 1000 and record["manifest"]["seed"] == 920
    assert record["manifest_sha256"] == manifest_digest(record["manifest"])
    identity = record["persisted_identity"]
    assert (identity["hands"], identity["sha256"]) == expected_identity(0, 1000)
    assert record["runs"] == 20 and record["warmups"] == 1 and record["cache"] == "cold"
    modes = {f"{report}/{loader}" for report in ("bounded", "materialized") for loader in ("individual", "automatic")}
    assert set(record["samples"]) == set(record["medians"]) == set(record["p95_ms"]) == modes
    digests = set()
    for mode, samples in record["samples"].items():
        assert len(samples) == 20
        digests.update(sample["digest"] for sample in samples)
        for metric in ("summary_ms", "first_page_ms", "enumeration_ms", "cpu_ms"):
            values = sorted(sample[metric] for sample in samples)
            assert record["medians"][mode][metric] == statistics.median(values)
            assert record["p95_ms"][mode][metric] == values[18]
        if mode.startswith("bounded/"):
            assert all(sample["instrumentation"]["peak_buffered_hands"] <= 128 for sample in samples)
    assert len(digests) == 1
