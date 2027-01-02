"""Measure persisted Draw Research on isolated synthetic SQLite databases."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import platform
import random
import shutil
import sqlite3
import statistics
import sys
import time
import tracemalloc
from collections import Counter
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

# Always benchmark this checkout, even when another FPDB is installed.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


FIXTURE = Path("tests/fixtures/hands/pokerstars/draw/triple_draw.txt")
SOURCE_ID = "35839001292"


def _arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hands", type=int, nargs="+", default=[1, 10, 40, 100])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--memory", action="store_true", help="Trace allocations in a separate run")
    parser.add_argument("--loader", choices=("automatic", "individual"), default="automatic")
    parser.add_argument("--paired", action="store_true", help="Interleave both loaders on the same database")
    parser.add_argument("--seed", type=int, default=920)
    args = parser.parse_args()
    if min(args.hands) < 1 or args.runs < 1 or args.warmups < 0:
        parser.error("hands and runs must be positive, warmups non-negative")
    return args


def _database(root: Path, folder: Path, count: int):
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database

    folder.mkdir()
    config_path = folder / "HUD_config.xml"
    shutil.copyfile(root / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))
    db_file = str(folder / "benchmark.sqlite3")
    params = config.get_db_parameters()
    params.update({
        "db-host": "localhost", "db-server": "sqlite", "db-port": 5432,
        "db-name": db_file, "db-user": "wave9-test", "db-password": "unused",
        "db-backend": 4, "db-databaseName": db_file, "db-path": "",
    })
    setattr(config, "get_db_parameters", lambda: params)
    db = Database(config)
    db.recreate_tables()
    _populate(root, folder, count, config, db)
    return db


def _populate(root: Path, folder: Path, count: int, config, db):
    """Import declared synthetic fixture copies into an already isolated database."""
    from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
    from fpdb_3_legacy.Importer import Importer

    folder.mkdir(parents=True, exist_ok=True)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.setCallHud(False)
    importer.database = db
    source = (root / FIXTURE).read_text(encoding="utf-8")
    if SOURCE_ID not in source:
        raise ValueError("unexpected Triple Draw fixture")
    for index in range(count):
        path = folder / f"hand_{index:05d}.txt"
        path.write_text(source.replace(SOURCE_ID, str(98000000000 + index), 1), encoding="utf-8")
        # This isolated synthetic workload declares its fixture origin for
        # analytics selection. It does not certify archived hand provenance.
        importer.addImportFile(str(path), "PokerStars",
                               source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    with contextlib.redirect_stdout(io.StringIO()):
        imported = importer.runImport()[0]
    # Importer.__del__ closes its database. Ownership returns to this benchmark.
    setattr(importer, "database", None)
    if imported != count:
        db.disconnect()
        raise RuntimeError(f"expected {count} hands, imported {imported}")


def _measure(db, runs: int, warmups: int, memory: bool):
    from fpdb_3_legacy import research_draw_advantage as research

    if db.connection is None:
        raise RuntimeError("benchmark database disconnected before measurement")
    # Test-only rules do not certify a room's cap or reopening policy.
    profile = research.DrawRuleProfile("wave9-benchmark-fixture-v1", {0: Decimal("0.10"),
        1: Decimal("0.10"), 2: Decimal("0.20"), 3: Decimal("0.20")}, 4)

    def analyze():
        return research.run_draw_advantage_research(
            db, {"game": ["27_3draw"]}, rule_profile_for_hand=lambda _hand: profile,
        )

    for _ in range(warmups):
        analyze()
    if db.connection is None:
        raise RuntimeError("benchmark database disconnected during warmup")
    def counted_run():
        statements: Counter[str] = Counter()

        def trace(sql):
            statements[sql.lstrip().split(None, 1)[0].upper()] += 1

        db.connection.set_trace_callback(trace)
        try:
            result = analyze()
        finally:
            db.connection.set_trace_callback(None)
        return result, statements

    report, statements = counted_run()
    digest = hashlib.sha256(json.dumps(report.as_dict(), sort_keys=True, default=str).encode()).hexdigest()
    del report
    db._gameinfo_cache.clear()
    cold_report, cold_statements = counted_run()
    if hashlib.sha256(json.dumps(cold_report.as_dict(), sort_keys=True, default=str).encode()).hexdigest() != digest:
        raise RuntimeError("cold and warm report digests differ")
    del cold_report
    durations = []
    for _ in range(runs):
        start = time.perf_counter()
        report = analyze()
        durations.append((time.perf_counter() - start) * 1000)
        del report
    peak = None
    if memory:
        tracemalloc.start()
        report = analyze()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        del report

    stages, report = _measure_stages(analyze)
    return {
        "statements": dict(statements), "selects": statements["SELECT"],
        "cold_statements": dict(cold_statements), "cold_selects": cold_statements["SELECT"],
        "median_ms": round(statistics.median(durations), 3),
        "p95_ms": round(sorted(durations)[max(0, (95 * len(durations) + 99) // 100 - 1)], 3),
        "peak_traced_bytes": peak, "stages_ms": stages,
        "decision_contexts": report.coverage["decision_contexts"], "report_sha256": digest,
    }


def _measure_stages(analyze):
    from fpdb_3_legacy import Hand
    from fpdb_3_legacy import research_draw_advantage as research

    # Instrument a separate pass to keep measurement overhead out of timings.
    stages: dict[str, float] = {"load_ms": 0.0, "reconstruction_ms": 0.0}
    original_factory, original_decisions = Hand.hand_factory, research._hand_decisions

    def timed_factory(*args, **kwargs):
        start = time.perf_counter()
        try:
            return original_factory(*args, **kwargs)
        finally:
            stages["load_ms"] += (time.perf_counter() - start) * 1000

    def timed_decisions(*args, **kwargs):
        start = time.perf_counter()
        try:
            return original_decisions(*args, **kwargs)
        finally:
            stages["reconstruction_ms"] += (time.perf_counter() - start) * 1000

    with patch.object(Hand, "hand_factory", timed_factory), patch.object(research, "_hand_decisions", timed_decisions):
        start = time.perf_counter()
        report = analyze()
        total = (time.perf_counter() - start) * 1000
    stages["other_ms"] = total - stages["load_ms"] - stages["reconstruction_ms"]
    return {key: round(value, 3) for key, value in stages.items()}, report


def _individual_loader(db, _hand_ids):
    from fpdb_3_legacy.Hand import hand_factory

    return lambda hand_id: hand_factory(hand_id, db.config, db)


def _paired(db, runs: int, warmups: int, seed: int):
    from fpdb_3_legacy import research_draw_advantage as research

    # Interleave modes to reduce the effect of host load and thermal drift.
    profile = research.DrawRuleProfile(
        "wave9-benchmark-fixture-v1", {0: Decimal("0.10"), 1: Decimal("0.10"), 2: Decimal("0.20"), 3: Decimal("0.20")}, 4
    )
    rng = random.Random(seed)  # nosec B311  # Reproducible benchmark ordering only.
    times: dict[str, list[float]] = {"individual": [], "automatic": []}
    hashes = set()
    original = research._default_hand_loader
    for iteration in range(warmups + runs):
        order = ["individual", "automatic"]
        rng.shuffle(order)
        for mode in order:
            selected = _individual_loader if mode == "individual" else original
            with patch.object(research, "_default_hand_loader", selected):
                start = time.perf_counter()
                report = research.run_draw_advantage_research(
                    db, {"game": ["27_3draw"]}, rule_profile_for_hand=lambda _hand: profile
                )
                elapsed = (time.perf_counter() - start) * 1000
            hashes.add(hashlib.sha256(json.dumps(report.as_dict(), sort_keys=True, default=str).encode()).hexdigest())
            if iteration >= warmups:
                times[mode].append(round(elapsed, 3))
    if len(hashes) != 1:
        raise RuntimeError("paired report digests differ")
    return {
        "times_ms": times,
        "median_ms": {mode: statistics.median(values) for mode, values in times.items()},
        "p95_ms": {
            mode: sorted(values)[max(0, (95 * len(values) + 99) // 100 - 1)] for mode, values in times.items()
        },
        "report_sha256": next(iter(hashes)),
    }


def main():
    from fpdb_3_legacy import research_draw_advantage as research

    args = _arguments()
    root = Path.cwd()
    loader = (
        patch.object(research, "_default_hand_loader", _individual_loader)
        if args.loader == "individual" and not args.paired
        else contextlib.nullcontext()
    )
    with loader, TemporaryDirectory(prefix="fpdb-wave9-benchmark-") as temp:
        for count in args.hands:
            db = _database(root, Path(temp) / str(count), count)
            try:
                result = _paired(db, args.runs, args.warmups, args.seed) if args.paired else _measure(
                    db, args.runs, args.warmups, args.memory
                )
                result.update(hands=count, loader="paired" if args.paired else args.loader, runs=args.runs, warmups=args.warmups,
                              python=platform.python_version(), sqlite=sqlite3.sqlite_version)
                print(json.dumps(result, sort_keys=True), flush=True)
            finally:
                db.disconnect()


if __name__ == "__main__":
    main()
