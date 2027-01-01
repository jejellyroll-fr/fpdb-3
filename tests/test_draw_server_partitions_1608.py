"""Server partition orchestration checks without a running database."""

from types import SimpleNamespace

import pytest

from tools import benchmark_draw_server_partitions as benchmark
from tools.draw_benchmark_population import expected_identity


def test_server_partitions_reconcile(monkeypatch):
    def worker(_args, start, count):
        _, identity = expected_identity(start, count)
        return {
            "start": start,
            "count": count,
            "identity_sha256": identity,
            "bounded": {"digest": "same"},
            "materialized": {"digest": "same"},
        }

    monkeypatch.setattr(benchmark, "run_worker", worker)
    monkeypatch.setattr(benchmark, "checkout_revision", lambda: {"sha": "abc", "dirty": False})
    monkeypatch.setattr(benchmark, "ensure_capacity", lambda *_args: None)
    args = SimpleNamespace(hands=5, partition_size=3, seed=920, backend="mariadb", reserve_mib=128, require_clean=True)
    rows = []
    benchmark.run_all(args, rows.append)
    assert [row["count"] for row in rows[:-1]] == [3, 2]
    assert rows[-1]["hands"] == 5
    assert "no full-population" in rows[-1]["scope"]


@pytest.mark.parametrize("failure", ["identity", "digest"])
def test_server_partitions_reject_invalid_evidence(monkeypatch, failure):
    def worker(_args, start, count):
        _, identity = expected_identity(start, count)
        return {
            "start": start,
            "count": count,
            "identity_sha256": "bad" if failure == "identity" else identity,
            "bounded": {"digest": "a"},
            "materialized": {"digest": "b"},
        }

    monkeypatch.setattr(benchmark, "run_worker", worker)
    monkeypatch.setattr(benchmark, "ensure_capacity", lambda *_args: None)
    args = SimpleNamespace(hands=1, partition_size=1, seed=920, backend="mariadb", reserve_mib=128, require_clean=False)
    with pytest.raises(RuntimeError, match="mismatch"):
        benchmark.run_all(args, lambda _row: None)


def test_server_partitions_require_clean_checkout(monkeypatch):
    monkeypatch.setattr(benchmark, "checkout_revision", lambda: {"sha": "abc", "dirty": True})
    with pytest.raises(RuntimeError, match="clean checkout"):
        benchmark.run_all(SimpleNamespace(require_clean=True), lambda _row: None)
