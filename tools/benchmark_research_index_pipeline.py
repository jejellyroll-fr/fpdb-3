"""Profile the complete Draw Research pipeline on disposable databases."""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import time
import tracemalloc
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.benchmark_wave9_draw_research import _database


@contextmanager
def _trace_statements(db, counts):
    def trace(sql):
        counts["sql_" + sql.lstrip().split(None, 1)[0].upper()] += 1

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


def profile(db, runs: int = 3, memory: bool = False) -> dict:
    """Keep instrumentation outside the timing runs and verify report identity."""
    from fpdb_3_legacy import player_situations
    from fpdb_3_legacy import research_draw_advantage as research
    from fpdb_3_legacy.research_action_index import ResearchActionIndex

    rules = research.DrawRuleProfile(
        "index-pipeline-fixture-v1",
        {0: Decimal("0.10"), 1: Decimal("0.10"), 2: Decimal("0.20"), 3: Decimal("0.20")},
        4,
    )

    def analyze():
        return research.run_draw_advantage_research(
            db, {"game": ["27_3draw"]}, rule_profile_for_hand=lambda _hand: rules,
        )

    def digest(report):
        return hashlib.sha256(json.dumps(report.as_dict(), sort_keys=True, default=str).encode()).hexdigest()

    counts = Counter()
    index_sizes = []
    ordered = player_situations._ordered_rows
    index_init = ResearchActionIndex.__init__

    def count_order(rows):
        counts["normalizations"] += 1
        counts["normalization_sorts"] += isinstance(rows, dict)
        return ordered(rows)

    def count_index(index, hand_id, rows):
        counts["indexes"] += 1
        index_sizes.append(len(rows))
        return index_init(index, hand_id, rows)

    with patch.object(player_situations, "_ordered_rows", count_order), patch.object(
        ResearchActionIndex, "__init__", count_index,
    ), _trace_statements(db, counts):
        report = analyze()
    reference = digest(report)
    coverage = dict(report.coverage)
    del report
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
        "counts": dict(counts), "index_action_counts": index_sizes,
        "coverage": coverage, "report_sha256": reference,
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
