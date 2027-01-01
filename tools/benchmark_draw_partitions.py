"""Profile a large Draw population in independently verified SQLite partitions.

Each partition runs in a fresh process and is deleted after measurement. These
samples describe partition costs, and cannot establish full-population latency.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import platform
import shutil
import sqlite3
import statistics
import subprocess  # nosec B404
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if __package__:
    from tools.benchmark_draw_stream import (
        checkout_revision,
        import_population,
        measure,
        measure_stages,
        verify_persisted_identity,
    )
    from tools.draw_benchmark_population import expected_identity
else:
    from benchmark_draw_stream import (
        checkout_revision,
        import_population,
        measure,
        measure_stages,
        verify_persisted_identity,
    )
    from draw_benchmark_population import expected_identity


TIMING_METRICS = ("summary_ms", "first_page_ms", "enumeration_ms", "cpu_ms")


def run_partition(start, count, seed, reference=True, stages=False, runs=1, warmups=0):
    """Import and measure one disjoint range, verifying persisted hand identities."""
    if runs < 1 or warmups < 0:
        raise ValueError("invalid repetition count")
    setup = time.perf_counter()
    with TemporaryDirectory(prefix="fpdb-draw-partition-") as temp:
        profile = Path(temp) / "profile"
        profile.mkdir()
        with patch.dict(os.environ, {"FPDB_DATA_DIR": str(profile)}):
            return _measure_partition(Path(temp), start, count, seed, reference, stages, setup, runs, warmups)


def _check_population_coverage(result, count):
    coverage = result["coverage"]
    if (coverage["selected_hands"] != count or coverage["selected_action_ids"] < count
            or coverage["decision_contexts"] < count):
        raise RuntimeError("benchmark population was not selected and analyzed in full")


def _measure_partition(temp, start, count, seed, reference, stages, setup, runs=1, warmups=0):
    db, manifest = import_population(temp / "db", count, seed, start=start)
    try:
        setup_ms = (time.perf_counter() - setup) * 1000
        identity = verify_persisted_identity(db, start, count)
        samples = []
        bounded = None
        digest = None
        for iteration in range(warmups + runs):
            db._gameinfo_cache.clear()
            result = measure(db, "bounded", "automatic")
            _check_population_coverage(result, count)
            if digest is None:
                digest = result["digest"]
            elif result["digest"] != digest:
                raise RuntimeError("repeated bounded report digests differ")
            if iteration >= warmups:
                if bounded is None:
                    bounded = result
                samples.append({metric: result[metric] for metric in TIMING_METRICS})
        reference_digest = None
        if reference:
            reference = measure(db, "materialized", "automatic")
            if reference["coverage"] != bounded["coverage"]:
                raise RuntimeError("bounded and materialized report coverage differs")
            reference_digest = reference["digest"]
            if reference_digest != bounded["digest"]:
                raise RuntimeError("bounded and materialized report digests differ")
        output = {"start": start, "count": count, "identity_sha256": identity["sha256"], "manifest": manifest,
                "setup_ms": round(setup_ms, 3), "bounded": bounded, "reference_digest": reference_digest,
                "stages_ms": measure_stages(db) if stages else None}
        if runs > 1 or warmups:
            output["timing_samples"] = samples
        return output
    finally:
        db.disconnect()


def partitions(count, size):
    for start in range(0, count, size):
        yield start, min(size, count - start)


def ensure_capacity(count, reserve_mib, free_bytes):
    """Reject a partition when its estimated working space would consume the reserve."""
    required = (reserve_mib + 64) * 1024 ** 2 + count * 256 * 1024
    if free_bytes < required:
        raise RuntimeError(f"insufficient temporary space: need an estimated {required} bytes, have {free_bytes}")


def run_worker(start, count, seed, reference, stages, runs=1, warmups=0):
    args = [sys.executable, str(Path(__file__).resolve()), "--worker-start", str(start),
            "--worker-count", str(count), "--seed", str(seed)]
    if not reference:
        args.append("--bounded-only")
    if stages:
        args.append("--stages")
    if runs != 1 or warmups:
        args.extend(["--runs", str(runs), "--warmups", str(warmups)])
    result = subprocess.run(args, capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep
    if result.returncode:
        raise RuntimeError(f"partition {start} failed: {result.stderr[-2000:]}")
    return json.loads(result.stdout)


def _accumulate_samples(sums, samples):
    if len(samples) != len(sums):
        raise RuntimeError("partition timing sample count mismatch")
    for aggregate, sample in zip(sums, samples, strict=True):
        for metric in TIMING_METRICS:
            value = sample[metric]
            if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise RuntimeError("invalid partition timing sample")
            aggregate[metric] += value


def _timing_summary(sums, runs, warmups):
    return {"runs": runs, "warmups": warmups, "partition_time_sums_ms": sums,
            "partition_sum_medians_ms": {m: statistics.median(s[m] for s in sums) for m in TIMING_METRICS},
            "partition_sum_p95_ms": {m: sorted(s[m] for s in sums)[(95 * runs + 99) // 100 - 1]
                                     for m in TIMING_METRICS},
            "p95_label": "nearest rank" if runs >= 20 else "exploratory until at least 20 samples"}


def run_all(count, size, seed, reference, stages, emit, require_clean=False, reserve_mib=128, runs=1, warmups=0):
    """Emit completed partitions and a final summary only after reconciliation."""
    if runs < 1 or warmups < 0:
        raise ValueError("invalid repetition count")
    revision = checkout_revision()
    if require_clean and revision["dirty"]:
        raise RuntimeError("a clean checkout is required")
    total = 0
    chain = hashlib.sha256()
    sums = [{metric: 0.0 for metric in TIMING_METRICS} for _ in range(runs)] if runs > 1 or warmups else []
    for start, length in partitions(count, size):
        ensure_capacity(length, reserve_mib, shutil.disk_usage(gettempdir()).free)
        result = run_worker(start, length, seed, reference, stages, runs, warmups)
        expected_count, expected_hash = expected_identity(start, length)
        if result["start"] != start or result["count"] != expected_count or result["identity_sha256"] != expected_hash:
            raise RuntimeError("partition identity mismatch")
        total += expected_count
        chain.update(bytes.fromhex(result["identity_sha256"]))
        if sums:
            _accumulate_samples(sums, result["timing_samples"])
        emit({"type": "partition", **result})
    if total != count:
        raise RuntimeError("partition count mismatch")
    if checkout_revision() != revision:
        raise RuntimeError("checkout changed during profiling")
    summary = {"type": "summary", "hands": total, "partition_size": size, "identity_chain_sha256": chain.hexdigest(),
          "seed": seed, "reference_checked": reference, "revision": revision,
          "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
          "platform": platform.platform(), "machine": platform.machine(),
          "reserve_mib": reserve_mib,
          "scope": "independent partitions; not a full-population latency or memory measurement"}
    if sums:
        summary.update(_timing_summary(sums, runs, warmups))
    emit(summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hands", type=int, default=1000)
    parser.add_argument("--partition-size", type=int, default=1000)
    parser.add_argument("--max-hands", type=int, default=1000, help="Explicit total population ceiling")
    parser.add_argument("--seed", type=int, default=920)
    parser.add_argument("--bounded-only", action="store_true", help="Skip the materialized reference comparison")
    parser.add_argument("--stages", action="store_true", help="Run a separate stage profile per partition")
    parser.add_argument("--require-clean", action="store_true", help="Reject a modified checkout")
    parser.add_argument("--reserve-mib", type=int, default=128, help="Free disk reserve for each partition")
    parser.add_argument("--runs", type=int, default=1, help="Measured repetitions per partition")
    parser.add_argument("--warmups", type=int, default=0, help="Unmeasured repetitions per partition")
    parser.add_argument("--worker-start", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--worker-count", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.runs < 1 or args.warmups < 0:
        parser.error("invalid repetition count")
    if args.worker_start is not None:
        if args.worker_start < 0 or args.worker_count is None or args.worker_count < 1:
            parser.error("invalid worker range")
        with contextlib.redirect_stdout(io.StringIO()):
            result = run_partition(args.worker_start, args.worker_count, args.seed, not args.bounded_only, args.stages,
                                   args.runs, args.warmups)
        print(json.dumps(result, sort_keys=True))
        return
    if args.hands < 1 or args.partition_size < 1 or args.hands > args.max_hands or args.reserve_mib < 0:
        parser.error("invalid population, partition size or ceiling")
    run_all(args.hands, args.partition_size, args.seed, not args.bounded_only, args.stages,
            lambda row: print(json.dumps(row, sort_keys=True), flush=True), args.require_clean, args.reserve_mib,
            args.runs, args.warmups)


if __name__ == "__main__":
    main()
