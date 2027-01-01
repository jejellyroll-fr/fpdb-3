"""Profile diverse persisted Draw populations in disposable SQLite databases."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import platform
import random
import shutil
import sqlite3
import statistics
import subprocess
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# The standalone script needs the repository root on sys.path first.
# pylint: disable=wrong-import-position
from tools.draw_benchmark_population import (  # noqa: E402
    HAND_HEADER,
    expected_identity,
    generate_population,
    identity_digest,
    manifest_digest,
)

# pylint: enable=wrong-import-position

ROOT = Path(__file__).resolve().parents[1]
MAX_SELECT_LATENCY_MS = 100.0


def verify_persisted_identity(db, start, count):
    """Check imported hand IDs independently of either Research report mode."""
    cursor = db.get_cursor()
    try:
        # The Hands schema stores siteHandNo as an integer on all backends.
        cursor.execute("SELECT siteHandNo FROM Hands ORDER BY siteHandNo")
        actual = identity_digest(row[0] for row in cursor)
    finally:
        cursor.close()
    if actual != expected_identity(start, count):
        raise RuntimeError("persisted hand identities differ from the requested range")
    return {"hands": actual[0], "sha256": actual[1]}


def population_batches(history: Path, batch_size: int):
    """Split generated histories at hand headers, keeping at most one batch in memory."""
    if batch_size < 1:
        raise ValueError("import batch size must be positive")
    lines, hands, index = [], 0, 0
    with history.open(encoding="utf-8") as source:
        for line in source:
            if HAND_HEADER.match(line):
                if hands == batch_size:
                    path = history.with_name(f"import-batch-{index}.txt")
                    try:
                        path.write_text("".join(lines), encoding="utf-8")
                        yield path, hands
                    finally:
                        path.unlink(missing_ok=True)
                    lines, hands, index = [], 0, index + 1
                hands += 1
            lines.append(line)
        if hands:
            path = history.with_name(f"import-batch-{index}.txt")
            try:
                path.write_text("".join(lines), encoding="utf-8")
                yield path, hands
            finally:
                path.unlink(missing_ok=True)


def import_population(folder: Path, count: int, seed: int, *, start: int = 0, server_params=None,
                      import_batch_size: int = 0):
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
    from fpdb_3_legacy.Importer import Importer

    folder.mkdir()
    manifest = generate_population(ROOT, folder / "history.txt", count, seed, start=start)
    config_path = folder / "HUD_config.xml"
    shutil.copyfile(ROOT / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))
    db_file = str(folder / "benchmark.sqlite3")
    params = config.get_db_parameters()
    if server_params is None:
        params.update({
            "db-host": "localhost", "db-server": "sqlite", "db-port": 5432,
            "db-name": db_file, "db-user": "draw-benchmark", "db-password": "unused",
            "db-backend": 4, "db-databaseName": db_file, "db-path": "",
        })
    else:
        # The server runner creates a fresh, uniquely named database before this
        # destructive schema initialization. Never pass an existing database.
        params.update(server_params)
    setattr(config, "get_db_parameters", lambda: params)
    db = Database(config)
    try:
        db.recreate_tables()
        if count:
            history = folder / "history.txt"
            batches = population_batches(history, import_batch_size) if import_batch_size else [(history, count)]
            with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet):
                for path, expected in batches:
                    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
                    # The constructor opens its own connection. Release it before
                    # handing the importer the benchmark's shared database.
                    importer.database.close_connection()
                    importer.database = db
                    try:
                        # The generated benchmark is a simulated PokerStars.COM
                        # source, not a claim about the origin of the templates.
                        # Explicit declaration makes its synthetic rows eligible
                        # for the same Research queries as a resolved import.
                        importer.addImportFile(
                            str(path), "PokerStars",
                            source_declaration=SourceDeclaration(
                                "PokerStars.COM", SourceKind.NATIVE, producer="synthetic-draw-benchmark"
                            ),
                        )
                        imported = importer.runImport()[0]
                        if imported != expected:
                            raise RuntimeError(f"expected {expected} hands in batch, imported {imported}")
                    finally:
                        importer.database = None
                        importer.close()
        return db, manifest
    except Exception:
        db.disconnect()
        raise


def open_existing_population(folder: Path):
    """Open a previously imported benchmark database without initializing it."""
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database

    db_file = folder / "benchmark.sqlite3"
    if not db_file.is_file() or not (folder / "HUD_config.xml").is_file():
        raise ValueError("missing benchmark database or configuration")
    config = Config(file=str(folder / "HUD_config.xml"))
    params = config.get_db_parameters()
    params.update({"db-host": "localhost", "db-server": "sqlite", "db-port": 5432,
                   "db-name": str(db_file), "db-user": "draw-benchmark", "db-password": "unused",
                   "db-backend": 4, "db-databaseName": str(db_file), "db-path": ""})
    setattr(config, "get_db_parameters", lambda: params)
    return Database(config)


class BenchmarkDiskFull(sqlite3.OperationalError):
    """A disk-full error reported by an isolated benchmark worker."""

    sqlite_errorcode = sqlite3.SQLITE_FULL


def isolated_rss(folder, mode, loader, filters):
    """Measure one report in a fresh process, excluding population import."""
    request = {"folder": str(folder.resolve()), "mode": mode, "loader": loader, "filters": filters}
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--rss-worker"],
                            input=json.dumps(request), capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode == 2:
        try:
            failure = json.loads(result.stderr.splitlines()[-1])
        except (ValueError, IndexError):
            failure = {}
        if isinstance(failure, dict) and failure.get("reason") == "sqlite_disk_full":
            raise BenchmarkDiskFull("RSS worker ran out of disk space")
    if result.returncode:
        raise RuntimeError(f"RSS worker failed: {result.stderr[-2000:]}")
    return json.loads(result.stdout)


def collect_isolated_rss(folder, combinations, filters, digests):
    samples = {}
    for mode, loader in combinations:
        sample = isolated_rss(folder, mode, loader, filters)
        if sample["digest"] not in digests:
            raise RuntimeError("isolated RSS evidence digest differs")
        samples[f"{mode}/{loader}"] = sample["peak_rss_bytes"]
    return samples


def isolated_process_peak_rss():
    """Linux VmHWM describes the current address space after exec."""
    from fpdb_3_legacy.research_draw_stream import _process_peak_rss

    if sys.platform.startswith("linux"):
        try:
            status = Path("/proc/self/status").read_text(encoding="ascii")
            return next(int(line.split()[1]) * 1024 for line in status.splitlines() if line.startswith("VmHWM:"))
        except (OSError, ValueError, StopIteration, IndexError):
            return None
    return _process_peak_rss()


def rss_worker():
    request = json.load(sys.stdin)
    if request["mode"] not in {"bounded", "materialized"} or request["loader"] not in {"automatic", "individual"}:
        raise ValueError("invalid RSS worker mode or loader")
    with contextlib.redirect_stdout(io.StringIO()):
        db = open_existing_population(Path(request["folder"]))
        try:
            result = measure(db, request["mode"], request["loader"], filters=request["filters"])
            rss = isolated_process_peak_rss()
        finally:
            db.disconnect()
    print(json.dumps({"peak_rss_bytes": rss, "digest": result["digest"]}))


def remove_draw_evidence(db):
    """Inject missing evidence in a labelled subset of the disposable database."""
    cursor = db.get_cursor()
    try:
        cursor.execute(
            "UPDATE HandsActions SET numDiscarded=NULL, cardsDiscarded=NULL "
            "WHERE actionType=? AND handId % 11 = 0", ("discards",)
        )
        changed = cursor.rowcount
        db.connection.commit()
        return changed
    finally:
        cursor.close()


def _portable_evidence(value):
    """Replace only the database-local player ID in a persisted source identity."""
    if isinstance(value, dict):
        return {
            key: (
                [*item[:4], None, *item[5:]]
                if key == "source_identity" and isinstance(item, (list, tuple)) and len(item) == 10
                else _portable_evidence(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_portable_evidence(item) for item in value]
    return value


def _hash_item(digest, value, *, portable=False):
    if portable:
        value = _portable_evidence(value)
    data = json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()
    digest.update(len(data).to_bytes(8, "big"))
    digest.update(data)


def report_digest(summary, details, *, portable=False):
    """Hash ordered evidence separately from aggregates without collecting the bounded rows."""
    digest = hashlib.sha256()
    coverage = dict(summary.coverage)
    for field in ("unreconciled_decisions", "transition_unreconciled_hands",
                  "coverage_unreconciled_count", "transition_errors_count"):
        coverage.pop(field, None)
    matrices = [
        {k: v for k, v in row.items() if k not in ("pairwise_cells", "multiway_opening_decisions")}
        for row in summary.draw_matrix
    ]
    _hash_item(digest, ([r.as_dict() for r in summary.rates], coverage, matrices,
                        summary.transition_rates, summary.transition_breakdown), portable=portable)
    for kind in ("decisions", "pairs", "multiway_opening", "transitions", "transition_details",
                 "coverage_unreconciled", "transition_errors"):
        _hash_item(digest, kind)
        for row in details(kind):
            _hash_item(digest, row, portable=portable)
    return digest.hexdigest()


def reference_details(report, kind):
    if kind == "pairs":
        for group in report.draw_matrix:
            keys = {k: group[k] for k in ("variant", "rule_version", "draw_number", "position")}
            for cell in group["pairwise_cells"]:
                yield dict(cell) | keys
    elif kind == "multiway_opening":
        for group in report.draw_matrix:
            yield from group["multiway_opening_decisions"]
    else:
        yield from {
            "decisions": report.decision_ledger, "transitions": report.transition_ledger,
            "transition_details": report.transition_details,
            "coverage_unreconciled": report.coverage.get("unreconciled_decisions", ()),
            "transition_errors": report.coverage.get("transition_unreconciled_hands", ()),
        }[kind]


def measure(db, mode, loader, trace_memory=False, filters=None, select_latency_ms=0.0):
    validate_select_latency(select_latency_ms)
    from fpdb_3_legacy import research_draw_advantage as research
    from fpdb_3_legacy import research_draw_stream as stream
    from tools.benchmark_wave9_draw_research import _individual_loader

    statements = Counter()

    def trace(sql):
        words = sql.lstrip().split(None, 1)
        if words:
            command = words[0].upper()
            statements[command] += 1
            if command == "SELECT" and select_latency_ms:
                # Model one fixed round trip per source SELECT. The private
                # detail spool uses a separate connection and is unaffected.
                time.sleep(select_latency_ms / 1000)

    selected = _individual_loader if loader == "individual" else research._default_hand_loader
    with patch.object(research, "_default_hand_loader", selected), patch.object(stream, "_default_hand_loader", selected):
        if trace_memory:
            tracemalloc.start()
        db.connection.set_trace_callback(trace)
        start, cpu = time.perf_counter(), time.process_time()
        try:
            if mode == "bounded":
                with stream.open_draw_research(db, filters or {}) as snapshot:
                    summary_ms = (time.perf_counter() - start) * 1000
                    coverage = dict(snapshot.summary.coverage)
                    first = snapshot.page("decisions", 127)
                    first_page_ms = (time.perf_counter() - start) * 1000
                    del first
                    digest = report_digest(snapshot.summary, snapshot.iter_details)
                    instrumentation = dict(snapshot.instrumentation)
                    enumeration_ms = (time.perf_counter() - start) * 1000
            else:
                report = research.run_draw_advantage_research(db, filters or {})
                coverage = dict(report.coverage)
                summary_ms = (time.perf_counter() - start) * 1000
                first_page_ms = summary_ms
                digest = report_digest(report, lambda kind: reference_details(report, kind))
                instrumentation = {"peak_rss_bytes": stream._process_peak_rss()}
                enumeration_ms = (time.perf_counter() - start) * 1000
            elapsed_cpu = (time.process_time() - cpu) * 1000
            peak = tracemalloc.get_traced_memory()[1] if trace_memory else None
        finally:
            db.connection.set_trace_callback(None)
            if trace_memory:
                tracemalloc.stop()
    return {
        "summary_ms": round(summary_ms, 3), "first_page_ms": round(first_page_ms, 3),
        "enumeration_ms": round(enumeration_ms, 3), "cpu_ms": round(elapsed_cpu, 3),
        "statements": dict(statements), "peak_traced_bytes": peak,
        "select_latency_ms": select_latency_ms,
        "injected_delay_ms": round(statements["SELECT"] * select_latency_ms, 3),
        "instrumentation": instrumentation, "digest": digest,
        "coverage": {key: coverage.get(key, 0) for key in
                     ("selected_hands", "selected_action_ids", "decision_contexts")},
    }



class _ExclusiveStages:
    """Accumulate nested wall times without charging children to their parents."""

    def __init__(self, clock=time.perf_counter):
        self.clock = clock
        self.elapsed = Counter()
        self.stack = []

    @contextlib.contextmanager
    def stage(self, name):
        frame = [self.clock(), 0.0]
        self.stack.append(frame)
        try:
            yield
        finally:
            duration = self.clock() - frame[0]
            self.stack.pop()
            self.elapsed[name] += duration - frame[1]
            if self.stack:
                self.stack[-1][1] += duration


class _TimedCursor:
    """Measure source SQL execution and row transfer, including cursor iteration."""

    def __init__(self, cursor, stages):
        self.cursor = cursor
        self.stages = stages

    def __getattr__(self, name):
        return getattr(self.cursor, name)

    def execute(self, *args, **kwargs):
        with self.stages.stage("sql_and_transfer"):
            self.cursor.execute(*args, **kwargs)
        return self

    def fetchone(self):
        with self.stages.stage("sql_and_transfer"):
            return self.cursor.fetchone()

    def fetchall(self):
        with self.stages.stage("sql_and_transfer"):
            return self.cursor.fetchall()

    def fetchmany(self, *args):
        with self.stages.stage("sql_and_transfer"):
            return self.cursor.fetchmany(*args)

    def __iter__(self):
        return self

    def __next__(self):
        with self.stages.stage("sql_and_transfer"):
            return next(self.cursor)


class _TimedConnection:
    """Include direct connection cursors used by the individual hand loader."""

    def __init__(self, connection, stages):
        self.connection = connection
        self.stages = stages

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def cursor(self, *args, **kwargs):
        return _TimedCursor(self.connection.cursor(*args, **kwargs), self.stages)


def measure_stages(db, filters=None, *, cold_cache=False):
    """Profile bounded execution separately from the paired timing samples."""
    from fpdb_3_legacy import Hand
    from fpdb_3_legacy import research_draw_advantage as research
    from fpdb_3_legacy import research_draw_stream as stream

    stages = _ExclusiveStages()
    connection = db.connection
    if cold_cache:
        db._gameinfo_cache.clear()
    factory, decisions, pages = Hand.hand_factory, research._hand_decisions, stream._selection_pages

    def timed(name, function):
        def call(*args, **kwargs):
            with stages.stage(name):
                return function(*args, **kwargs)
        return call

    def timed_pages(*args, **kwargs):
        iterator = iter(pages(*args, **kwargs))
        while True:
            try:
                with stages.stage("selection"):
                    page = next(iterator)
            except StopIteration:
                return
            yield page

    acquire = db.worker_connection
    return_worker = db._return_worker_connection

    @contextlib.contextmanager
    def timed_worker():
        with acquire() as worker:
            yield _TimedConnection(worker, stages)

    def timed_return(worker):
        with stages.stage("sql_and_transfer"):
            return return_worker(worker)

    with (patch.object(db, "connection", _TimedConnection(connection, stages)),
          patch.object(db, "cursor", _TimedCursor(db.cursor, stages)),
          patch.object(db, "worker_connection", timed_worker),
          patch.object(db, "_return_worker_connection", timed_return),
          patch.object(Hand, "hand_factory", timed("hand_construction", factory)),
          patch.object(research, "_hand_decisions", timed("decision_context", decisions)),
          patch.object(stream, "_selection_pages", timed_pages)):
        start = time.perf_counter()
        with stream.open_draw_research(db, filters or {}) as snapshot:
            summary = time.perf_counter() - start
            start_hash = time.perf_counter()
            report_digest(snapshot.summary, snapshot.iter_details)
            serialization = time.perf_counter() - start_hash
    elapsed = stages.elapsed
    elapsed["aggregation_and_spooling"] = summary - sum(elapsed.values())
    elapsed["enumeration_and_serialization"] = serialization
    return {key: round(value * 1000, 3) for key, value in elapsed.items()}


def validate_select_latency(value):
    if not math.isfinite(value) or not 0 <= value <= MAX_SELECT_LATENCY_MS:
        raise ValueError(f"SELECT latency must be between 0 and {MAX_SELECT_LATENCY_MS} ms")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hands", type=int, nargs="+", default=[0, 1, 39, 40, 127, 128, 129, 1000])
    parser.add_argument("--seed", type=int, default=920)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--memory", action="store_true", help="Run separate traced-allocation samples")
    parser.add_argument("--isolated-rss", action="store_true", help="Measure RSS per mode in fresh processes")
    parser.add_argument("--import-batch-size", type=int, default=0,
                        help="Import setup in batches of this many hands (0 uses one file)")
    parser.add_argument("--rss-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--bounded-only", action="store_true")
    parser.add_argument("--missing-evidence", action="store_true", help="Null draw evidence on every 11th hand key")
    parser.add_argument("--player", help="Select a synthetic player, for example Draw0")
    parser.add_argument("--draw-number", type=int, help="Select a draw round")
    parser.add_argument("--stages", action="store_true", help="Run separate bounded stage instrumentation")
    parser.add_argument("--cache", choices=("warm", "cold"), default="warm",
                        help="Cold clears the application game-info cache, not the OS cache")
    parser.add_argument("--select-latency-ms", type=float, default=0.0,
                        help="Simulate a fixed delay per source SELECT on SQLite")
    parser.add_argument("--max-hands", type=int, default=1000, help="Explicit resource ceiling")
    parser.add_argument("--check-capacity", action="store_true", help="Print a disk estimate without importing")
    parser.add_argument("--estimated-disk-budget-mib", type=int,
                        help="Reject runs whose estimated temporary disk use exceeds this budget")
    args = parser.parse_args()
    try:
        validate_select_latency(args.select_latency_ms)
    except ValueError as exc:
        parser.error(str(exc))
    invalid_size = min(args.hands) < 0 or max(args.hands) > args.max_hands
    invalid_budget = args.estimated_disk_budget_mib is not None and args.estimated_disk_budget_mib < 1
    if invalid_size or invalid_budget or args.runs < 1 or args.warmups < 0 or args.import_batch_size < 0:
        parser.error("invalid size, ceiling, runs or warmups")
    return args


def disk_capacity(counts, free_bytes, budget_mib=None):
    """Plan conservatively from the measured 10k spool; this is not a disk quota."""
    mib = 1024 ** 2
    # 256 KiB/hand includes headroom above the observed ~119 KB/hand spool
    # for the database and input history. Keep a fixed reserve for small runs.
    estimated = 64 * mib + sum(counts) * 256 * 1024
    return {"estimated_bytes": estimated, "free_bytes": free_bytes, "budget_mib": budget_mib,
            "within_free_space": estimated <= free_bytes,
            "within_budget": budget_mib is None or estimated <= budget_mib * mib}


def checkout_revision():
    """Identify the checkout and whether the benchmark was run with local edits."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()

    return {"sha": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain"))}


def selected_filters(args):
    filters = {"player": [args.player]} if args.player else {}
    if args.draw_number is not None:
        filters["draw_number"] = [args.draw_number, args.draw_number]
    return filters


def preflight(args):
    if not args.check_capacity and args.estimated_disk_budget_mib is None:
        return None
    capacity = disk_capacity(args.hands, shutil.disk_usage(gettempdir()).free, args.estimated_disk_budget_mib)
    allowed = capacity["within_free_space"] and capacity["within_budget"]
    if args.check_capacity or not allowed:
        print(json.dumps({"disk_capacity": capacity, "run_allowed": allowed}, sort_keys=True), flush=True)
    if not allowed:
        raise SystemExit(2)
    return capacity


def report_disk_full(args, capacity):
    """Write an aborted record outside the successful sample stream."""
    print(json.dumps({
        "status": "aborted", "reason": "sqlite_disk_full", "hands": args.hands,
        "seed": args.seed, "revision": checkout_revision(), "disk_capacity": capacity,
        "free_bytes_at_failure": shutil.disk_usage(gettempdir()).free,
    }, sort_keys=True), file=sys.stderr, flush=True)
    raise SystemExit(2) from None


def main():
    args = parse_args()
    capacity = None
    try:
        if args.rss_worker:
            rss_worker()
            return
        capacity = preflight(args)
        if not args.check_capacity:
            run_benchmark(args, capacity)
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_FULL:
            raise
        report_disk_full(args, capacity)


def run_benchmark(args, capacity):
    rng = random.Random(args.seed)  # nosec B311 - paired ordering
    with TemporaryDirectory(prefix="fpdb-draw-benchmark-") as temp:
        for count in args.hands:
            setup = time.perf_counter()
            db, manifest = import_population(Path(temp) / str(count), count, args.seed,
                                             import_batch_size=args.import_batch_size)
            try:
                identity = verify_persisted_identity(db, 0, count)
                injected = remove_draw_evidence(db) if args.missing_evidence else 0
                filters = selected_filters(args)
                setup_ms = (time.perf_counter() - setup) * 1000
                combinations = [("bounded", "automatic")] if args.bounded_only else [
                    (mode, loader) for mode in ("materialized", "bounded") for loader in ("individual", "automatic")
                ]
                samples = {f"{mode}/{loader}": [] for mode, loader in combinations}
                digests = set()
                for iteration in range(args.warmups + args.runs):
                    order = list(combinations)
                    rng.shuffle(order)
                    for mode, loader in order:
                        if args.cache == "cold":
                            db._gameinfo_cache.clear()
                        result = measure(db, mode, loader, filters=filters, select_latency_ms=args.select_latency_ms)
                        digests.add(result["digest"])
                        if iteration >= args.warmups:
                            samples[f"{mode}/{loader}"].append(result)
                if len(digests) != 1:
                    raise RuntimeError("paired evidence digests differ")
                traced = {}
                rss = collect_isolated_rss(Path(temp) / str(count), combinations, filters, digests) if args.isolated_rss else {}
                if args.memory:
                    for mode, loader in combinations:
                        result = measure(db, mode, loader, trace_memory=True, filters=filters,
                                         select_latency_ms=args.select_latency_ms)
                        if result["digest"] not in digests:
                            raise RuntimeError("traced evidence digest differs")
                        traced[f"{mode}/{loader}"] = result["peak_traced_bytes"]
                stages = measure_stages(db, filters, cold_cache=args.cache == "cold") if args.stages else None
                medians = {key: {metric: statistics.median(s[metric] for s in rows)
                                 for metric in ("summary_ms", "first_page_ms", "enumeration_ms", "cpu_ms")}
                           for key, rows in samples.items()}
                print(json.dumps({
                    "manifest": manifest, "manifest_sha256": manifest_digest(manifest), "persisted_identity": identity,
                    "setup_ms": round(setup_ms, 3),
                    "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                    "platform": platform.platform(), "machine": platform.machine(), "revision": checkout_revision(),
                    "runs": args.runs, "warmups": args.warmups,
                    "import_batch_size": args.import_batch_size,
                    "max_hands": args.max_hands, "samples": samples, "medians": medians,
                    "disk_capacity": capacity,
                    "traced_bytes": traced, "isolated_peak_rss_bytes": rss, "stages_ms": stages, "cache": args.cache,
                    "select_latency_ms": args.select_latency_ms,
                    "filters": filters, "injected_missing_actions": injected,
                    "p95_ms": {key: {metric: sorted(row[metric] for row in rows)[(95 * len(rows) + 99) // 100 - 1]
                                     for metric in ("summary_ms", "first_page_ms", "enumeration_ms", "cpu_ms")}
                               for key, rows in samples.items()},
                    "p95_label": "nearest-rank, 20 or more samples" if args.runs >= 20 else "exploratory until at least 20 samples",
                }, sort_keys=True), flush=True)
            finally:
                db.disconnect()


if __name__ == "__main__":
    main()
