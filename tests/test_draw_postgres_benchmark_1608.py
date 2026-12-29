"""Controls for the isolated PostgreSQL Draw benchmark."""

import json
import os
import subprocess  # nosec B404
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from tools.benchmark_draw_postgres import CountedCursor

ROOT = Path(__file__).resolve().parents[1]


def test_cursor_counts_and_delays_only_selects(monkeypatch):
    from collections import Counter

    from tools import benchmark_draw_postgres as benchmark

    sleep = Mock()
    monkeypatch.setattr(benchmark.time, "sleep", sleep)
    original = Mock()
    counts = Counter()
    cursor = CountedCursor(original, counts, 2)
    cursor.execute(" SELECT 1")
    cursor.execute("SET TRANSACTION READ ONLY")
    assert counts == {"SELECT": 1, "SET": 1}
    sleep.assert_called_once_with(0.002)
    assert original.execute.call_count == 2


@pytest.mark.parametrize("delay", [-1, float("nan"), float("inf"), 101, 1e300])
def test_cursor_rejects_invalid_delays(delay):
    with pytest.raises(ValueError, match="SELECT latency"):
        CountedCursor(Mock(), {}, delay)


def test_main_connection_and_get_cursor_are_counted_once(monkeypatch):
    from tools import benchmark_draw_postgres as benchmark

    class Database:
        def __init__(self):
            self.connection = Mock()

        def get_cursor(self):
            return self.connection.cursor()

        def worker_connection(self):
            raise AssertionError("unused")

    sleep = Mock()
    monkeypatch.setattr(benchmark.time, "sleep", sleep)
    db = Database()
    original = db.connection
    with benchmark.count_statements(db, 2) as counts:
        db.connection.cursor().execute("SELECT 1")
        db.get_cursor().execute("SELECT 2")
    assert db.connection is original
    assert counts == {"SELECT": 2}
    assert sleep.call_count == 2


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get("FPDB_RUN_DRAW_POSTGRES_BENCHMARK") != "1",
                    reason="requires an explicitly requested local PostgreSQL cluster")
def test_local_postgres_benchmark():
    result = subprocess.run(  # nosec B603
        [sys.executable, "tools/benchmark_draw_postgres.py", "--hands", "8", "--runs", "1", "--warmups", "0"],
        cwd=ROOT, capture_output=True, text=True, check=True,  # nosec B603
    )
    report = json.loads(result.stdout)
    assert len(report["samples"]) == 4
    assert len({row["digest"] for rows in report["samples"].values() for row in rows}) == 1
    assert all(rows[0]["statements"]["SELECT"] > 0 for rows in report["samples"].values())
