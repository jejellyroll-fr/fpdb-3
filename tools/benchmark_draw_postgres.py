"""Profile Draw Research on a temporary, loopback-only PostgreSQL cluster (#1608)."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import platform
import random
import secrets
import shlex
import shutil
import socket
import statistics
import subprocess  # nosec B404
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@contextlib.contextmanager
def temporary_postgres(directory: Path):
    """Start only a newly initialized cluster. Never connect to an existing server."""
    initdb, pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
    if not initdb or not pg_ctl:
        raise RuntimeError("initdb and pg_ctl must be on PATH")
    initdb = str(Path(initdb).resolve())
    pg_ctl = str(Path(pg_ctl).resolve())
    data = directory / "pgdata"
    password = secrets.token_urlsafe(32)
    password_file = directory / "password"
    with os.fdopen(os.open(password_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        stream.write(password + "\n")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    try:
        subprocess.run(["initdb", "-D", str(data), "-U", "fpdb", "--auth=scram-sha-256",  # nosec B603 B607
                        "--pwfile", str(password_file), "--encoding=UTF8", "--no-locale"],
                       executable=initdb, check=True, capture_output=True)  # nosec B603 B607
    finally:
        password_file.unlink(missing_ok=True)
    options = shlex.join(["-h", "127.0.0.1", "-p", str(port), "-k", str(directory)])
    try:
        subprocess.run(["pg_ctl", "-D", str(data), "-w", "-l", str(directory / "postgres.log"), "-o", options, "start"],  # nosec B603 B607
                       executable=pg_ctl, check=True, capture_output=True)  # nosec B603 B607
        import psycopg

        with psycopg.connect(host="127.0.0.1", port=port, user="fpdb", password=password, dbname="postgres",
                             autocommit=True) as connection:
            connection.execute("CREATE DATABASE fpdb_draw_benchmark")
            version = connection.info.server_version
        yield {"host": "127.0.0.1", "port": port, "user": "fpdb", "database": "fpdb_draw_benchmark",
               "password": password, "version": version}
    finally:
        if (data / "postmaster.pid").exists():
            subprocess.run(["pg_ctl", "-D", str(data), "-w", "-m", "fast", "stop"], executable=pg_ctl,
                           check=True, capture_output=True)  # nosec B603 B607


def import_population(directory: Path, count: int, seed: int, pg: dict):
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tools.draw_benchmark_population import generate_population

    directory.mkdir()
    history = directory / "history.txt"
    manifest = generate_population(ROOT, history, count, seed)
    config_path = directory / "HUD_config.xml"
    shutil.copyfile(ROOT / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update({"db-server": "postgresql", "db-backend": Database.PGSQL, "db-host": pg["host"],
                   "db-port": pg["port"], "db-name": pg["database"], "db-databaseName": pg["database"],
                   "db-user": pg["user"], "db-password": pg["password"], "db-path": ""})
    config.get_db_parameters = lambda: params
    db = Database(config)
    try:
        db.recreate_tables()
        if count:
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database = db
            importer.addImportFile(str(history), "PokerStars")
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    imported = importer.runImport()[0]
            finally:
                importer.database = None
            if imported != count:
                raise RuntimeError(f"expected {count} hands, imported {imported}")
        return db, manifest
    except BaseException:
        db.disconnect()
        raise


class CountedCursor:
    def __init__(self, cursor, statements, delay):
        from tools.benchmark_draw_stream import validate_select_latency

        validate_select_latency(delay)
        self.cursor, self.statements, self.delay = cursor, statements, delay

    def execute(self, query, *args, **kwargs):
        command = str(query).lstrip().split(None, 1)[0].upper()
        self.statements[command] += 1
        if command == "SELECT" and self.delay:
            time.sleep(self.delay / 1000)
        return self.cursor.execute(query, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class CountedConnection:
    def __init__(self, connection, statements, delay):
        self.connection, self.statements, self.delay = connection, statements, delay

    def cursor(self, *args, **kwargs):
        return CountedCursor(self.connection.cursor(*args, **kwargs), self.statements, self.delay)

    def __getattr__(self, name):
        return getattr(self.connection, name)


@contextlib.contextmanager
def count_statements(db, delay):
    statements = Counter()
    connection = db.worker_connection

    @contextlib.contextmanager
    def worker_connection():
        with connection() as conn:
            yield CountedConnection(conn, statements, delay)

    with (patch.object(db, "connection", CountedConnection(db.connection, statements, delay)),
          patch.object(db, "worker_connection", worker_connection)):
        yield statements


def measure(db, mode, loader, delay=0.0):
    from fpdb_3_legacy import research_draw_advantage as research
    from fpdb_3_legacy import research_draw_stream as stream
    from tools.benchmark_draw_stream import reference_details, report_digest
    from tools.benchmark_wave9_draw_research import _individual_loader

    selected = _individual_loader if loader == "individual" else research._default_hand_loader
    with (patch.object(research, "_default_hand_loader", selected),
          patch.object(stream, "_default_hand_loader", selected), count_statements(db, delay) as statements):
        start, cpu = time.perf_counter(), time.process_time()
        if mode == "bounded":
            # Server snapshots require the default loader. Individual loading
            # is supplied inside the patched default loader on the worker.
            with stream.open_draw_research(db, {}) as snapshot:
                summary_ms = (time.perf_counter() - start) * 1000
                snapshot.page("decisions", 127)
                first_page_ms = (time.perf_counter() - start) * 1000
                digest = report_digest(snapshot.summary, snapshot.iter_details)
                instrumentation = dict(snapshot.instrumentation)
        else:
            report = research.run_draw_advantage_research(db, {})
            summary_ms = (time.perf_counter() - start) * 1000
            first_page_ms = summary_ms
            digest = report_digest(report, lambda kind: reference_details(report, kind))
            instrumentation = {}
        return {"summary_ms": round(summary_ms, 3), "first_page_ms": round(first_page_ms, 3),
                "enumeration_ms": round((time.perf_counter() - start) * 1000, 3),
                "cpu_ms": round((time.process_time() - cpu) * 1000, 3),
                "statements": dict(statements), "digest": digest, "instrumentation": instrumentation,
                "process_peak_rss_bytes": stream._process_peak_rss()}


def collect_samples(db, args, rng):
    samples = {f"{mode}/{loader}": [] for mode in ("materialized", "bounded")
               for loader in ("individual", "automatic")}
    if args.bounded_only:
        samples = {"bounded/automatic": []}
    digests = set()
    for iteration in range(args.warmups + args.runs):
        order = list(samples)
        rng.shuffle(order)
        for key in order:
            mode, loader = key.split("/")
            result = measure(db, mode, loader, args.select_latency_ms)
            digests.add(result["digest"])
            if iteration >= args.warmups:
                samples[key].append(result)
    if len(digests) != 1:
        raise RuntimeError("paired evidence digests differ")
    traced = {}
    if args.memory:
        for key in samples:
            mode, loader = key.split("/")
            tracemalloc.start()
            try:
                result = measure(db, mode, loader, args.select_latency_ms)
                traced[key] = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            if result["digest"] not in digests:
                raise RuntimeError("traced evidence digest differs")
    return samples, traced


def main():
    from tools.benchmark_draw_stream import validate_select_latency
    from tools.draw_benchmark_population import manifest_digest

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hands", type=int, default=40)
    parser.add_argument("--max-hands", type=int, default=1000)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--seed", type=int, default=920)
    parser.add_argument("--select-latency-ms", type=float, default=0.0)
    parser.add_argument("--bounded-only", action="store_true", help="Measure only bounded automatic loading")
    parser.add_argument("--memory", action="store_true", help="Run separate traced-allocation samples")
    args = parser.parse_args()
    try:
        validate_select_latency(args.select_latency_ms)
    except ValueError as exc:
        parser.error(str(exc))
    if not 0 <= args.hands <= args.max_hands or args.runs < 1 or args.warmups < 0:
        parser.error("invalid size, ceiling, runs, warmups or latency")
    rng = random.Random(args.seed)  # nosec B311 - benchmark ordering
    clean_env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    with TemporaryDirectory(prefix="fpdb-draw-pg-") as temp, patch.dict(os.environ, clean_env, clear=True):
        directory = Path(temp)
        with temporary_postgres(directory) as pg:
            # Localhost connection shortcuts in Database must target this cluster.
            env = {"PGHOST": pg["host"], "PGPORT": str(pg["port"]), "PGUSER": pg["user"],
                   "PGDATABASE": pg["database"], "PGPASSWORD": pg["password"]}
            with patch.dict(os.environ, env):
                setup = time.perf_counter()
                db, manifest = import_population(directory / "population", args.hands, args.seed, pg)
                setup_ms = round((time.perf_counter() - setup) * 1000, 3)
                try:
                    samples, traced = collect_samples(db, args, rng)
                    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
                                              capture_output=True, text=True).stdout.strip()  # nosec B603 B607
                    dirty = bool(subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, check=True,
                                                capture_output=True, text=True).stdout)  # nosec B603 B607
                    print(json.dumps({"manifest": manifest, "manifest_sha256": manifest_digest(manifest),
                                      "revision": revision, "dirty": dirty, "machine": platform.machine(),
                                      "postgres_version": pg["version"], "python": platform.python_version(),
                                      "setup_ms": setup_ms, "traced_bytes": traced,
                                      "platform": platform.platform(), "runs": args.runs, "warmups": args.warmups,
                                      "select_latency_ms": args.select_latency_ms, "samples": samples,
                                      "median_summary_ms": {key: statistics.median(row["summary_ms"] for row in rows)
                                                           for key, rows in samples.items()}}, sort_keys=True))
                finally:
                    db.disconnect()


if __name__ == "__main__":
    main()
