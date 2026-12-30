"""Controls for the isolated server benchmark's tracing and database lifecycle."""

import sqlite3
import sys
from types import SimpleNamespace

import pytest

from tools.benchmark_draw_server import _Connection, _instrument_workers, disposable_database
from tools.benchmark_draw_stream import _portable_evidence


def test_server_rejects_bad_population_before_measurement(monkeypatch):
    from contextlib import nullcontext

    from tools import benchmark_draw_server as benchmark

    closed = []
    db = SimpleNamespace(disconnect=lambda: closed.append(True))
    monkeypatch.setattr(benchmark, "disposable_database", lambda *_args: nullcontext(({}, "test")))
    monkeypatch.setattr(benchmark, "import_population", lambda *_args, **_kwargs: (db, {}))

    def reject(*_args):
        raise RuntimeError("identities differ")

    monkeypatch.setattr(benchmark, "verify_persisted_identity", reject)
    monkeypatch.setattr(benchmark, "measure", lambda *_args: pytest.fail("must not measure"))
    with pytest.raises(RuntimeError, match="identities differ"):
        benchmark.run("mysql", "127.0.0.1", 3306, "user", "", 3, 920, 1, 0)
    assert closed == [True]


def test_portable_evidence_removes_only_the_local_player_id():
    source = [7, 2, 1, "Alice", 42, 8, 100, 200, None, False]
    original = {"nested": [{"source_identity": source}]}
    other = {"nested": [{"source_identity": [*source[:4], 99, *source[5:]]}]}
    assert _portable_evidence(original) == _portable_evidence(other)
    other["nested"][0]["source_identity"][3] = "Bob"
    assert _portable_evidence(original) != _portable_evidence(other)
    assert source[4] == 42


def test_trace_counts_calls_rows_and_transactions_only_during_measurement(monkeypatch):
    raw = sqlite3.connect(":memory:")
    connection = _Connection(raw, 1)
    waits, statements = [], []
    monkeypatch.setattr("tools.benchmark_draw_server.time.sleep", waits.append)
    try:
        connection.execute("CREATE TABLE t (n INTEGER)").close()
        connection.set_trace_callback(statements.append)
        cursor = connection.cursor()
        cursor.execute("INSERT INTO t VALUES (1), (2)")
        connection.commit()
        cursor.execute("SELECT n FROM t ORDER BY n")
        assert cursor.fetchone() == (1,)
        assert list(cursor) == [(2,)]
        cursor.close()
        connection.rollback()
        connection.set_trace_callback(None)
        assert statements == ["INSERT INTO t VALUES (1), (2)", "COMMIT", "SELECT n FROM t ORDER BY n", "ROLLBACK"]
        assert waits == [0.001] * 4
        assert connection.rows == 2
        connection.execute("SELECT 1").close()
        assert len(statements) == 4
    finally:
        raw.close()


def test_dedicated_worker_is_traced_and_delayed(monkeypatch):
    from contextlib import contextmanager

    raw = sqlite3.connect(":memory:")

    @contextmanager
    def acquire():
        yield raw

    db = SimpleNamespace(worker_connection=acquire)
    traced = _Connection(raw, 1)
    statements, waits = [], []
    monkeypatch.setattr("tools.benchmark_draw_server.time.sleep", waits.append)
    traced.set_trace_callback(statements.append)
    try:
        with _instrument_workers(db, traced), db.worker_connection() as worker:
            cursor = worker.cursor()
            cursor.execute("SELECT 42")
            assert cursor.fetchone() == (42,)
            cursor.close()
            worker.rollback()
        assert db.worker_connection is acquire
        assert statements == ["SELECT 42", "ROLLBACK"]
        assert waits == [0.001, 0.001]
        assert traced.rows == 1
        assert traced.delay_seconds > 0
    finally:
        raw.close()


@pytest.mark.parametrize("host", ["example.com", "192.168.1.1", "localhost"])
def test_server_benchmark_refuses_non_explicit_local_targets(host):
    with pytest.raises(ValueError, match="loopback"):
        with disposable_database("mariadb", host, 3306, "user", "password"):
            pytest.fail("must not connect")


def test_only_the_new_database_is_dropped_on_failure(monkeypatch):
    statements = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql):
            statements.append(sql)

        def fetchone(self):
            return ("13.1.2-MariaDB",)

    class Admin:
        closed = False

        def cursor(self):
            return Cursor()

        def close(self):
            self.closed = True

    admin = Admin()
    monkeypatch.setitem(sys.modules, "pymysql", SimpleNamespace(connect=lambda **kwargs: admin))
    with pytest.raises(RuntimeError, match="interrupted"):
        with disposable_database("mariadb", "127.0.0.1", 3306, "user", "password") as (params, _):
            name = params["db-databaseName"]
            raise RuntimeError("interrupted")
    assert name.startswith("fpdb_bench_")
    assert statements == [
        f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_bin",
        "SELECT VERSION()",
        f"DROP DATABASE `{name}`",
    ]
    assert admin.closed


def test_pool_rollback_is_traced_once_after_borrower_exits(monkeypatch):
    from contextlib import contextmanager

    raw = sqlite3.connect(":memory:")
    traced = _Connection(raw, 1)
    statements, waits = [], []
    monkeypatch.setattr("tools.benchmark_draw_server.time.sleep", waits.append)

    def return_worker(connection):
        connection.rollback()

    @contextmanager
    def acquire():
        try:
            yield raw
        finally:
            db._return_worker_connection(raw)

    db = SimpleNamespace(worker_connection=acquire, _return_worker_connection=return_worker)
    traced.set_trace_callback(statements.append)
    try:
        with _instrument_workers(db, traced), db.worker_connection() as worker:
            worker.execute("SELECT 1").close()
        assert statements == ["SELECT 1", "ROLLBACK"]
        assert waits == [0.001, 0.001]
        assert db._return_worker_connection is return_worker
    finally:
        raw.close()


def test_bounded_profile_rejects_population_above_resource_ceiling():
    from tools.benchmark_draw_server import profile_bounded

    with pytest.raises(ValueError, match="resource ceiling"):
        profile_bounded("mysql", "127.0.0.1", 3306, "user", "", 100000, 920, 10000, 4096)


def test_real_pool_return_rollback_is_traced_once_on_reuse(monkeypatch):
    from contextlib import contextmanager
    from queue import Queue
    from types import MethodType

    from fpdb_3_legacy.Database import Database

    raw = sqlite3.connect(":memory:")
    db = SimpleNamespace(_worker_conn_pool=Queue())
    db._return_worker_connection = MethodType(Database._return_worker_connection, db)
    db._worker_conn_pool.put(raw)

    @contextmanager
    def acquire():
        connection = db._worker_conn_pool.get_nowait()
        try:
            yield connection
        finally:
            db._return_worker_connection(connection)

    db.worker_connection = acquire
    traced = _Connection(raw, 1)
    statements, waits = [], []
    monkeypatch.setattr("tools.benchmark_draw_server.time.sleep", waits.append)
    traced.set_trace_callback(statements.append)
    try:
        with _instrument_workers(db, traced):
            for _ in range(2):
                with db.worker_connection() as worker:
                    cursor = worker.cursor()
                    cursor.execute("SELECT 42")
                    assert cursor.fetchone() == (42,)
                    cursor.close()
        assert statements == ["SELECT 42", "ROLLBACK", "SELECT 42", "ROLLBACK"]
        assert waits == [0.001] * 4
        assert traced.rows == 2
        traced.set_trace_callback(None)
        db._return_worker_connection(db._worker_conn_pool.get_nowait())
        assert len(statements) == 4
    finally:
        raw.close()
