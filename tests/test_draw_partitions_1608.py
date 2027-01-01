"""Controls for disjoint, reproducible Draw profiling partitions."""

import json
from pathlib import Path

import pytest

from tools.benchmark_draw_partitions import TIMING_METRICS, ensure_capacity, partitions, run_all


def test_partition_rejects_empty_research_even_when_identity_is_present(monkeypatch):
    from tools import benchmark_draw_partitions as benchmark

    monkeypatch.setattr(benchmark, "measure", lambda *_args: {
        "coverage": {"selected_hands": 0, "selected_action_ids": 0, "decision_contexts": 0},
        "digest": "empty",
    })
    with pytest.raises(RuntimeError, match="not selected and analyzed in full"):
        benchmark.run_partition(0, 3, 920)


def test_partition_retains_each_measured_sample_after_warmup():
    from tools.benchmark_draw_partitions import run_partition

    result = run_partition(0, 3, 920, runs=2, warmups=1)
    assert len(result["timing_samples"]) == 2
    assert all(set(sample) == set(TIMING_METRICS) for sample in result["timing_samples"])
    assert result["bounded"]["coverage"]["selected_hands"] == 3
from tools.draw_benchmark_population import FIRST_HAND, expected_identity, generate_population, identity_digest


def test_partition_histories_match_unpartitioned_population(tmp_path):
    whole = tmp_path / "whole.txt"
    root = Path(__file__).resolve().parents[1]
    generate_population(root, whole, 13, 920)
    pieces = []
    for start, count in partitions(13, 4):
        path = tmp_path / f"part-{start}.txt"
        generate_population(root, path, count, 920, start=start)
        pieces.append(path.read_bytes())
    assert b"".join(pieces) == whole.read_bytes()


def test_partition_identity_detects_duplicates_and_missing_rows():
    expected = expected_identity(3, 3)
    assert identity_digest([FIRST_HAND + 3, FIRST_HAND + 4, FIRST_HAND + 4]) != expected
    assert identity_digest([FIRST_HAND + 3, FIRST_HAND + 5]) != expected


def test_partitioned_persisted_reference():
    rows = []
    run_all(5, 3, 920, True, False, rows.append)
    assert [row["count"] for row in rows[:-1]] == [3, 2]
    assert all(row["reference_digest"] == row["bounded"]["digest"] for row in rows[:-1])
    assert rows[-1]["type"] == "summary" and rows[-1]["hands"] == 5
    assert json.loads(json.dumps(rows)) == rows


def test_invalid_population_ranges(tmp_path):
    with pytest.raises(ValueError):
        generate_population(Path(__file__).resolve().parents[1], tmp_path / "bad.txt", 1, 920, start=-1)


def test_disk_reserve_rejects_insufficient_space():
    ensure_capacity(1, 128, 256 * 1024 ** 2)
    with pytest.raises(RuntimeError, match="insufficient temporary space"):
        ensure_capacity(1000, 128, 256 * 1024 ** 2)


def test_repeated_partition_samples_reconcile_to_sweep_sums():
    rows = []
    run_all(5, 3, 920, True, False, rows.append, runs=3, warmups=1)
    summary = rows[-1]
    assert summary["runs"] == 3 and summary["warmups"] == 1
    assert summary["p95_label"].startswith("exploratory")
    assert all(row["reference_digest"] == row["bounded"]["digest"] for row in rows[:-1])
    for index, sums in enumerate(summary["partition_time_sums_ms"]):
        for metric in TIMING_METRICS:
            assert sums[metric] == sum(row["timing_samples"][index][metric] for row in rows[:-1])
    assert "not a full-population latency" in summary["scope"]


@pytest.mark.parametrize("runs,warmups", [(0, 0), (1, -1)])
def test_invalid_repetition_counts(runs, warmups):
    with pytest.raises(ValueError, match="repetition"):
        run_all(1, 1, 920, False, False, lambda _row: None, runs=runs, warmups=warmups)


def test_repeated_timing_rejects_missing_or_invalid_samples():
    from tools.benchmark_draw_partitions import _accumulate_samples

    sums = [{metric: 0.0 for metric in TIMING_METRICS}]
    with pytest.raises(RuntimeError, match="count mismatch"):
        _accumulate_samples(sums, [])
    for bad in (-1, float("nan"), float("inf")):
        sample = {metric: bad for metric in TIMING_METRICS}
        with pytest.raises(RuntimeError, match="invalid partition timing"):
            _accumulate_samples(sums, [sample])
