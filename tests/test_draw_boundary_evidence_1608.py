"""Reconcile the published paired SQLite boundary measurements."""

import hashlib
import json
import statistics
from pathlib import Path

from tools.draw_benchmark_population import expected_identity, manifest_digest

DATA = Path(__file__).resolve().parents[1] / "docs/benchmarks/draw-1608/sqlite-boundary-paired-cold-20.jsonl"
MODES = {f"{report}/{loader}" for report in ("bounded", "materialized") for loader in ("individual", "automatic")}
METRICS = ("summary_ms", "first_page_ms", "enumeration_ms", "cpu_ms")


def test_published_boundary_samples_reconcile():
    raw = DATA.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "956b1b8bea1454962afb1d6ae313f7698e9762314475065b46bd665a8a9a9ead"
    records = [json.loads(line) for line in raw.splitlines()]
    assert [record["manifest"]["hands"] for record in records] == [127, 128, 129]
    for record in records:
        manifest = record["manifest"]
        count = manifest["hands"]
        assert manifest["seed"] == 920 and record["cache"] == "cold"
        assert record["manifest_sha256"] == manifest_digest(manifest)
        assert all(sum(distribution.values()) == count for distribution in manifest["distribution"].values())
        assert (record["persisted_identity"]["hands"], record["persisted_identity"]["sha256"]) == expected_identity(0, count)
        assert record["runs"] == 20 and record["warmups"] == 1
        assert set(record["samples"]) == set(record["medians"]) == set(record["p95_ms"]) == MODES
        digests = set()
        for mode, samples in record["samples"].items():
            assert len(samples) == 20
            digests.update(sample["digest"] for sample in samples)
            for metric in METRICS:
                values = sorted(sample[metric] for sample in samples)
                assert record["medians"][mode][metric] == statistics.median(values)
                assert record["p95_ms"][mode][metric] == values[18]
            if mode.startswith("bounded/"):
                assert all(sample["instrumentation"]["peak_buffered_hands"] <= 128 for sample in samples)
        assert len(digests) == 1
