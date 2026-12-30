"""A disk-full benchmark must produce an explicit failed-run record."""

import json
import sqlite3
from types import SimpleNamespace

import pytest

from tools import benchmark_draw_stream as benchmark


def test_sqlite_full_reports_abort_without_a_success_sample(monkeypatch, capsys):
    args = SimpleNamespace(check_capacity=False, rss_worker=False, hands=[1000], seed=920)
    monkeypatch.setattr(benchmark, "parse_args", lambda: args)
    monkeypatch.setattr(benchmark, "preflight", lambda _args: {"within_free_space": True})
    monkeypatch.setattr(benchmark, "checkout_revision", lambda: {"sha": "test", "dirty": False})

    def full(_args, _capacity):
        connection = sqlite3.connect(":memory:")
        try:
            connection.execute("CREATE TABLE data (value BLOB)")
            connection.execute("PRAGMA max_page_count = 2")
            connection.execute("INSERT INTO data VALUES (zeroblob(1000000))")
        finally:
            connection.close()

    monkeypatch.setattr(benchmark, "run_benchmark", full)
    with pytest.raises(SystemExit) as exc:
        benchmark.main()
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    record = json.loads(output.err)
    assert record["status"] == "aborted" and record["reason"] == "sqlite_disk_full"
    assert record["hands"] == [1000] and record["free_bytes_at_failure"] >= 0


def test_other_sqlite_errors_are_not_reported_as_disk_full(monkeypatch):
    monkeypatch.setattr(benchmark, "parse_args", lambda: SimpleNamespace(check_capacity=False, rss_worker=False))
    monkeypatch.setattr(benchmark, "preflight", lambda _args: None)

    def fail(_args, _capacity):
        raise sqlite3.OperationalError("unexpected query error")

    monkeypatch.setattr(benchmark, "run_benchmark", fail)
    with pytest.raises(sqlite3.OperationalError, match="unexpected query error"):
        benchmark.main()


def test_isolated_worker_disk_full_is_reported_by_parent(monkeypatch, capsys, tmp_path):
    args = SimpleNamespace(check_capacity=False, rss_worker=False, hands=[1000], seed=920)
    monkeypatch.setattr(benchmark, "parse_args", lambda: args)
    monkeypatch.setattr(benchmark, "preflight", lambda _args: {"within_free_space": True})
    monkeypatch.setattr(benchmark, "checkout_revision", lambda: {"sha": "test", "dirty": False})
    worker_record = json.dumps({"status": "aborted", "reason": "sqlite_disk_full"})
    monkeypatch.setattr(benchmark.subprocess, "run",
                        lambda *a, **kw: SimpleNamespace(returncode=2, stderr=worker_record, stdout=""))
    monkeypatch.setattr(benchmark, "run_benchmark", lambda *_: benchmark.isolated_rss(tmp_path, "bounded", "automatic", {}))
    with pytest.raises(SystemExit) as exc:
        benchmark.main()
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    record = json.loads(output.err)
    assert record["reason"] == "sqlite_disk_full" and record["hands"] == [1000]


def test_rss_worker_reports_sqlite_full(monkeypatch, capsys):
    args = SimpleNamespace(rss_worker=True, hands=[1], seed=920)
    monkeypatch.setattr(benchmark, "parse_args", lambda: args)
    monkeypatch.setattr(benchmark, "checkout_revision", lambda: {"sha": "test", "dirty": False})

    def full():
        raise benchmark.BenchmarkDiskFull("full")

    monkeypatch.setattr(benchmark, "rss_worker", full)
    with pytest.raises(SystemExit) as exc:
        benchmark.main()
    assert exc.value.code == 2
    assert json.loads(capsys.readouterr().err)["reason"] == "sqlite_disk_full"
