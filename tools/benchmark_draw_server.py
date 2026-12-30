"""Profile Draw reports on a newly created, local disposable server database.

The supplied account must be able to create and drop databases. Only the
random database created by this process is initialized or dropped.
"""

from __future__ import annotations

import argparse
import contextlib
import math
import os
import platform
import random
import secrets
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

if __package__:
    from tools.benchmark_draw_stream import (
        checkout_revision,
        import_population,
        measure,
        measure_stages,
        reference_details,
        report_digest,
        verify_persisted_identity,
    )
    from tools.draw_benchmark_population import manifest_digest
else:
    from benchmark_draw_stream import (
        checkout_revision,
        import_population,
        measure,
        measure_stages,
        reference_details,
        report_digest,
        verify_persisted_identity,
    )
    from draw_benchmark_population import manifest_digest


class _Cursor:
    def __init__(self, cursor, connection):
        self.cursor = cursor
        self.connection = connection

    def execute(self, sql, *args, **kwargs):
        result = self.connection.call(str(sql), self.cursor.execute, sql, *args, **kwargs)
        return self if result is self.cursor else result

    def executemany(self, sql, *args, **kwargs):
        return self.connection.call(str(sql), self.cursor.executemany, sql, *args, **kwargs)

    def fetchone(self):
        result = self.connection.fetch(self.cursor.fetchone)
        self.connection.rows += result is not None
        return result

    def fetchall(self):
        result = self.connection.fetch(self.cursor.fetchall)
        self.connection.rows += len(result)
        return result

    def fetchmany(self, *args):
        result = self.connection.fetch(self.cursor.fetchmany, *args)
        self.connection.rows += len(result)
        return result

    def __iter__(self):
        iterator = iter(self.cursor)
        while True:
            try:
                row = self.connection.fetch(next, iterator)
            except StopIteration:
                return
            self.connection.rows += 1
            yield row

    def __enter__(self):
        self.cursor.__enter__()
        return self

    def __exit__(self, *args):
        return self.cursor.__exit__(*args)

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class _Connection:
    """Instrument client calls during measurement only, including transactions."""

    def __init__(self, connection, latency_ms):
        self.connection = connection
        self.latency = latency_ms / 1000
        self.callback = None
        self.rows = 0
        self.driver_seconds = 0.0
        self.delay_seconds = 0.0

    def set_trace_callback(self, callback):
        self.callback = callback
        if callback is not None:
            self.rows = 0
            self.driver_seconds = self.delay_seconds = 0.0

    def call(self, sql, function, *args, **kwargs):
        if self.callback is None:
            return function(*args, **kwargs)
        self.callback(sql)
        if self.latency:
            start = time.perf_counter()
            time.sleep(self.latency)
            self.delay_seconds += time.perf_counter() - start
        return self.fetch(function, *args, **kwargs)

    def fetch(self, function, *args, **kwargs):
        start = time.perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            if self.callback is not None:
                self.driver_seconds += time.perf_counter() - start

    def cursor(self, *args, **kwargs):
        return _Cursor(self.connection.cursor(*args, **kwargs), self)

    def execute(self, sql, *args, **kwargs):
        cursor = self.cursor()
        cursor.execute(sql, *args, **kwargs)
        return cursor

    def commit(self):
        return self.call("COMMIT", self.connection.commit)

    def rollback(self):
        return self.call("ROLLBACK", self.connection.rollback)

    def __getattr__(self, name):
        return getattr(self.connection, name)


class _PoolReturnConnection:
    """Observe the pool's rollback while retaining the underlying connection."""

    def __init__(self, connection, traced):
        self.connection = connection
        self.traced = traced

    def rollback(self):
        return self.traced.call("ROLLBACK", self.connection.rollback)

    def __getattr__(self, name):
        return getattr(self.connection, name)


@contextlib.contextmanager
def _instrument_workers(db, traced):
    """Include the dedicated bounded-report connection in the same trace."""
    acquire = db.worker_connection
    return_connection = db._return_worker_connection

    def observed_return(connection):
        if connection is not None and not isinstance(connection, _PoolReturnConnection):
            connection = _PoolReturnConnection(connection, traced)
        return return_connection(connection)

    @contextlib.contextmanager
    def instrumented():
        with acquire() as connection:
            if isinstance(connection, _PoolReturnConnection):
                connection = connection.connection
            worker = _Connection(connection, traced.latency * 1000)
            worker.callback = traced.callback
            try:
                yield worker
            finally:
                traced.rows += worker.rows
                traced.driver_seconds += worker.driver_seconds
                traced.delay_seconds += worker.delay_seconds

    with patch.object(db, "worker_connection", instrumented), patch.object(
        db, "_return_worker_connection", observed_return
    ):
        yield


@contextlib.contextmanager
def disposable_database(backend, host, port, user, password):
    """Create and later drop only the unpredictable database created here."""
    if host not in ("127.0.0.1", "::1") and not (backend == "postgresql" and Path(host).is_absolute()):
        raise ValueError("use a loopback address or PostgreSQL Unix socket")
    name = "fpdb_bench_" + secrets.token_hex(8)
    if backend == "postgresql":
        import psycopg
        from psycopg import sql

        admin = psycopg.connect(host=host, port=port, user=user, password=password, dbname="postgres", autocommit=True)
        create = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))
        drop = sql.SQL("DROP DATABASE {}").format(sql.Identifier(name))
    else:
        import pymysql

        admin = pymysql.connect(host=host, port=port, user=user, password=password, autocommit=True)
        create = f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_bin"
        drop = f"DROP DATABASE `{name}`"
    created = False
    try:
        with admin.cursor() as cursor:
            cursor.execute(create)
            created = True
            cursor.execute("SELECT VERSION()")
            version = cursor.fetchone()[0]
            if backend == "mariadb" and "mariadb" not in version.lower():
                raise ValueError("the server is not MariaDB")
            if backend == "mysql" and "mariadb" in version.lower():
                raise ValueError("use the MariaDB backend label for this server")
        yield {
            "db-host": host, "db-port": port, "db-user": user, "db-password": password,
            "db-server": "postgresql" if backend == "postgresql" else "mysql",
            "db-backend": 3 if backend == "postgresql" else 2,
            "db-name": name, "db-databaseName": name, "db-path": "",
        }, version
    finally:
        try:
            if created:
                with admin.cursor() as cursor:
                    cursor.execute(drop)
        finally:
            admin.close()


def portable_digest(db):
    """Compare the full materialized report, ignoring only local player IDs."""
    from fpdb_3_legacy import research_draw_advantage as research

    report = research.run_draw_advantage_research(db, {})
    return report_digest(report, lambda kind: reference_details(report, kind), portable=True)


def run(backend, host, port, user, password, hands, seed, runs, latency_ms, *, stages=False):
    rng = random.Random(seed)  # nosec B311  # deterministic measurement order
    with disposable_database(backend, host, port, user, password) as (params, version):
        with TemporaryDirectory(prefix="fpdb-draw-server-") as temp:
            db, manifest = import_population(Path(temp) / "import", hands, seed, server_params=params)
            try:
                identity = verify_persisted_identity(db, 0, hands)
            except BaseException:
                db.disconnect()
                raise
            original, original_cursor = db.connection, db.cursor
            traced = _Connection(original, latency_ms)
            db.connection, db.cursor = traced, traced.cursor()
            try:
                samples, digests = {}, set()
                for _ in range(runs):
                    order = [(mode, loader) for mode in ("materialized", "bounded")
                             for loader in ("individual", "automatic")]
                    rng.shuffle(order)
                    for mode, loader in order:
                        db._gameinfo_cache.clear()
                        with _instrument_workers(db, traced):
                            result = measure(db, mode, loader)
                        digests.add(result["digest"])
                        result["server_io"] = {
                            "rows_fetched": traced.rows,
                            "driver_ms": round(traced.driver_seconds * 1000, 3),
                            "injected_delay_ms": round(traced.delay_seconds * 1000, 3),
                        }
                        samples.setdefault(f"{mode}/{loader}", []).append(result)
                if len(digests) != 1:
                    raise RuntimeError("paired evidence digests differ")
                stage_times = None
                if stages:
                    with _instrument_workers(db, traced):
                        stage_times = measure_stages(db, cold_cache=True)
                # This independent reference pass is outside the timing samples.
                logical = portable_digest(db)
                reference, reference_manifest = import_population(Path(temp) / "sqlite-reference", hands, seed)
                try:
                    if manifest_digest(reference_manifest) != manifest_digest(manifest):
                        raise RuntimeError("reference population differs")
                    if verify_persisted_identity(reference, 0, hands) != identity:
                        raise RuntimeError("reference hand identities differ")
                    if portable_digest(reference) != logical:
                        raise RuntimeError("server and SQLite logical evidence differ")
                finally:
                    reference.disconnect()
                return {
                    "backend": backend, "server_version": version, "hands": hands,
                    "seed": seed, "runs": runs, "latency_ms_per_execute_or_transaction": latency_ms,
                    "cache": "application cold; OS and server caches retained",
                    "revision": checkout_revision(), "python": platform.python_version(),
                    "platform": platform.platform(), "manifest_sha256": manifest_digest(manifest),
                    "persisted_identity": identity,
                    "bounded_stages_ms": stage_times,
                    "samples": samples, "sqlite_reference_logical_sha256": logical,
                }
            finally:
                db.cursor.close()
                db.connection, db.cursor = original, original_cursor
                db.disconnect()


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("postgresql", "mysql", "mariadb"), required=True)
    parser.add_argument("--host", required=True, help="Loopback IP or PostgreSQL Unix socket directory")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--hands", type=int, default=128)
    parser.add_argument("--max-hands", type=int, default=128)
    parser.add_argument("--seed", type=int, default=920)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--latency-ms", type=float, default=0)
    parser.add_argument("--stages", action="store_true", help="Profile bounded stages in a separate pass")
    args = parser.parse_args()
    if not 0 < args.hands <= args.max_hands or args.runs < 1 or not math.isfinite(args.latency_ms) or args.latency_ms < 0:
        parser.error("invalid size, ceiling, runs or latency")
    result = run(args.backend, args.host, args.port, args.user, os.environ.get("FPDB_BENCH_PASSWORD", ""),
                 args.hands, args.seed, args.runs, args.latency_ms, stages=args.stages)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
