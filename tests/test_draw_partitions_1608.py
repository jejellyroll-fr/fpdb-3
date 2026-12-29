"""Controls for disjoint, reproducible Draw profiling partitions."""

import json
from pathlib import Path

import pytest

from tools.benchmark_draw_partitions import ensure_capacity, expected_identity, identity_digest, partitions, run_all
from tools.draw_benchmark_population import generate_population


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
    from tools.benchmark_draw_partitions import FIRST_HAND

    expected = expected_identity(3, 3)
    assert identity_digest([FIRST_HAND + 3, FIRST_HAND + 4, FIRST_HAND + 4]) != expected
    assert identity_digest([FIRST_HAND + 3, FIRST_HAND + 5]) != expected


def test_partitioned_persisted_reference(tmp_path):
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
