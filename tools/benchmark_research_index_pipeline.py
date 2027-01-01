"""Profile the complete Draw Research pipeline on disposable databases."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import time
import tracemalloc
import weakref
from collections import Counter
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.benchmark_wave9_draw_research import _database


@contextmanager
def _trace_statements(db, counts, select_shapes):
    def trace(sql):
        operation = sql.lstrip().split(None, 1)[0].upper()
        counts["sql_" + operation] += 1
        if operation == "SELECT":
            # SQLite expands parameters in trace callbacks. Retain only
            # a hash of the statement shape, never its parameter values.
            shape = re.sub(r"'(?:''|[^'])*'", "?", sql)
            shape = re.sub(r"\b\d+(?:\.\d+)?\b", "?", shape)
            shape = " ".join(shape.split())
            select_shapes[hashlib.sha256(shape.encode()).hexdigest()] += 1

    if db.backend == 4:
        db.connection.set_trace_callback(trace)
        try:
            yield
        finally:
            db.connection.set_trace_callback(None)
        return

    class Cursor:
        def __init__(self, cursor):
            self.cursor = cursor

        def execute(self, sql, *args, **kwargs):
            trace(sql)
            return self.cursor.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self.cursor, name)

    get_cursor = db.get_cursor
    with patch.object(db, "get_cursor", lambda *args, **kwargs: Cursor(get_cursor(*args, **kwargs))):
        yield


@contextmanager
def _instrument_pipeline(db, counts, index_sizes, index_refs, select_shapes):
    from fpdb_3_legacy import DerivedStats, player_situations
    from fpdb_3_legacy.research_action_index import ResearchActionIndex

    ordered = player_situations._ordered_rows
    index_init = ResearchActionIndex.__init__

    def count_order(rows):
        counts["normalizations"] += 1
        if isinstance(rows, dict):
            counts["normalization_sorts"] += 1
        return ordered(rows)

    def count_index(index, hand_id, rows):
        counts["indexes"] += 1
        index_sizes.append(len(rows))
        index_refs.append(weakref.ref(index))
        return index_init(index, hand_id, rows)

    def counted(function, name):
        def call(*args, **kwargs):
            counts[name] += 1
            return function(*args, **kwargs)
        return call

    # DerivedStats imports these functions directly. Instrument both bindings
    # so the producer and fallback paths are measured without counting a call twice.
    prefix_rows = player_situations._betting_prefix_rows
    situations = player_situations.enumerate_situations
    with ExitStack() as stack:
        for owner, name, replacement in (
            (player_situations, "_ordered_rows", count_order),
            (DerivedStats, "_ordered_rows", count_order),
            (player_situations, "_betting_prefix_rows", counted(prefix_rows, "betting_prefix_builds")),
            (DerivedStats, "_betting_prefix_rows", counted(prefix_rows, "betting_prefix_builds")),
            (player_situations, "enumerate_situations", counted(situations, "situation_builds")),
            (DerivedStats, "enumerate_situations", counted(situations, "situation_builds")),
            (DerivedStats.DerivedStats, "getNormalizedActionRows",
             counted(DerivedStats.DerivedStats.getNormalizedActionRows, "normalized_row_reads")),
            (ResearchActionIndex, "__init__", count_index),
        ):
            stack.enter_context(patch.object(owner, name, replacement))
        stack.enter_context(_trace_statements(db, counts, select_shapes))
        yield


def profile(db, runs: int = 3, memory: bool = False) -> dict:
    """Keep instrumentation outside the timing runs and verify report identity."""
    from fpdb_3_legacy import research_draw_advantage as research

    rules = research.DrawRuleProfile(
        "index-pipeline-fixture-v1",
        {0: Decimal("0.10"), 1: Decimal("0.10"), 2: Decimal("0.20"), 3: Decimal("0.20")},
        4,
    )

    def analyze():
        return research.run_draw_advantage_research(
            db, {"game": ["27_3draw"]}, rule_profile_for_hand=lambda _hand: rules,
        )

    def digest_value(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()

    def digest(report):
        return digest_value(report.as_dict())

    counts = Counter()
    select_shapes = Counter()
    index_sizes = []
    index_refs = []
    with _instrument_pipeline(db, counts, index_sizes, index_refs, select_shapes):
        report = analyze()
    reference = digest(report)
    coverage = dict(report.coverage)
    decision_keys = [row["decision_id"] for row in report.decision_ledger]
    decision_keys_sha256 = digest_value(decision_keys)
    rates_sha256 = digest_value(([rate.as_dict() for rate in report.rates], report.transition_rates))
    del report
    if any(ref() is not None for ref in index_refs):
        import gc

        gc.collect()
    if any(ref() is not None for ref in index_refs):
        raise RuntimeError("Research action index retained after the hand was released")
    cpu, elapsed = [], []
    for _ in range(runs):
        start_cpu, start = time.process_time_ns(), time.perf_counter_ns()
        report = analyze()
        elapsed.append((time.perf_counter_ns() - start) / 1e6)
        cpu.append((time.process_time_ns() - start_cpu) / 1e6)
        if digest(report) != reference:
            raise RuntimeError("Research report changed between passes")
        del report
    peak = None
    if memory:
        tracemalloc.start()
        try:
            report = analyze()
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        if digest(report) != reference:
            raise RuntimeError("Traced Research report differs")
    return {
        "counts": dict(counts), "index_action_counts": index_sizes, "select_shapes": dict(select_shapes),
        "coverage": coverage, "report_sha256": reference,
        "decision_keys_sha256": decision_keys_sha256, "rates_sha256": rates_sha256,
        "median_cpu_ms": round(statistics.median(cpu), 3),
        "median_elapsed_ms": round(statistics.median(elapsed), 3),
        "peak_traced_bytes": peak,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hands", type=int, nargs="+", default=[1, 10, 40])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--memory", action="store_true")
    args = parser.parse_args()
    if min(args.hands) < 1 or args.runs < 1:
        parser.error("hands and runs must be positive")
    root = Path(__file__).resolve().parents[1]
    results = {}
    with TemporaryDirectory(prefix="fpdb-index-pipeline-") as temp:
        for count in args.hands:
            db = _database(root, Path(temp) / str(count), count)
            try:
                results[count] = profile(db, args.runs, args.memory)
            finally:
                db.disconnect()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
