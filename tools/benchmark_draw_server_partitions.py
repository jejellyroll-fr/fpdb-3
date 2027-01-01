"""Verify Draw reports on a local server in independent, disposable partitions.

Partition results cannot establish full-population latency or peak memory.
Credentials are read from FPDB_BENCH_PASSWORD, never command arguments.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess  # nosec B404
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from unittest.mock import patch

from tools.benchmark_draw_partitions import _check_population_coverage, ensure_capacity, partitions
from tools.benchmark_draw_server import _Connection, _instrument_workers, disposable_database, portable_digest
from tools.benchmark_draw_stream import (
    checkout_revision,
    import_population,
    measure,
    measure_stages,
    verify_persisted_identity,
)
from tools.draw_benchmark_population import expected_identity, manifest_digest


def measure_partition(backend, host, port, user, password, start, count, seed, stages=False):
    """Check both report implementations and an independently imported SQLite reference."""
    started = time.perf_counter()
    with TemporaryDirectory(prefix="fpdb-draw-server-partition-") as temp:
        profile = Path(temp) / "profile"
        profile.mkdir()
        with patch.dict(os.environ, {"FPDB_DATA_DIR": str(profile)}):
            with disposable_database(backend, host, port, user, password) as (params, version):
                db, manifest = import_population(
                    Path(temp) / "server", count, seed, start=start, server_params=params, import_batch_size=100
                )
                try:
                    identity = verify_persisted_identity(db, start, count)
                    original, cursor = db.connection, db.cursor
                    traced = _Connection(original, 0)
                    db.connection, db.cursor = traced, traced.cursor()
                    try:
                        with _instrument_workers(db, traced):
                            db._gameinfo_cache.clear()
                            bounded = measure(db, "bounded", "automatic")
                            _check_population_coverage(bounded, count)
                            db._gameinfo_cache.clear()
                            materialized = measure(db, "materialized", "automatic")
                            if (
                                bounded["coverage"] != materialized["coverage"]
                                or bounded["digest"] != materialized["digest"]
                            ):
                                raise RuntimeError("bounded and materialized reports differ")
                            stage_times = measure_stages(db, cold_cache=True) if stages else None
                    finally:
                        db.cursor.close()
                        db.connection, db.cursor = original, cursor
                    logical = portable_digest(db)
                    reference, reference_manifest = import_population(Path(temp) / "sqlite", count, seed, start=start)
                    try:
                        if manifest_digest(manifest) != manifest_digest(reference_manifest):
                            raise RuntimeError("reference population differs")
                        if verify_persisted_identity(reference, start, count) != identity:
                            raise RuntimeError("reference identity differs")
                        if portable_digest(reference) != logical:
                            raise RuntimeError("server and SQLite logical reports differ")
                    finally:
                        reference.disconnect()
                    return {
                        "start": start,
                        "count": count,
                        "identity_sha256": identity["sha256"],
                        "manifest_sha256": manifest_digest(manifest),
                        "server_version": version,
                        "bounded": bounded,
                        "materialized": materialized,
                        "sqlite_reference_logical_sha256": logical,
                        "stages_ms": stage_times,
                        "elapsed_ms_including_setup": round((time.perf_counter() - started) * 1000, 3),
                    }
                finally:
                    db.disconnect()


def run_worker(args, start, count):
    command = [
        sys.executable,
        "-m",
        "tools.benchmark_draw_server_partitions",
        "--backend",
        args.backend,
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--user",
        args.user,
        "--seed",
        str(args.seed),
        "--worker-start",
        str(start),
        "--worker-count",
        str(count),
    ]
    if args.stages:
        command.append("--stages")
    # The executable and module are fixed. Arguments are passed without a shell.
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep
    if result.returncode:
        # Redact the supplied password from diagnostics before exposing them.
        diagnostic = result.stderr
        password = os.environ.get("FPDB_BENCH_PASSWORD", "")
        if password:
            diagnostic = diagnostic.replace(password, "[redacted]")
        raise RuntimeError(
            f"server partition {start} failed with exit status {result.returncode}: {diagnostic[-3000:]}"
        )
    return json.loads(result.stdout)


def run_all(args, emit):
    revision = checkout_revision()
    if args.require_clean and revision["dirty"]:
        raise RuntimeError("a clean checkout is required")
    total = 0
    chain = hashlib.sha256()
    for start, count in partitions(args.hands, args.partition_size):
        ensure_capacity(count, args.reserve_mib, shutil.disk_usage(gettempdir()).free)
        result = run_worker(args, start, count)
        expected_count, expected_hash = expected_identity(start, count)
        if (result["start"], result["count"], result["identity_sha256"]) != (start, expected_count, expected_hash):
            raise RuntimeError("partition identity mismatch")
        if result["bounded"]["digest"] != result["materialized"]["digest"]:
            raise RuntimeError("partition report digest mismatch")
        total += count
        chain.update(bytes.fromhex(expected_hash))
        emit({"type": "partition", **result})
    if total != args.hands or checkout_revision() != revision:
        raise RuntimeError("population or checkout changed during profiling")
    emit(
        {
            "type": "summary",
            "hands": total,
            "partition_size": args.partition_size,
            "identity_chain_sha256": chain.hexdigest(),
            "seed": args.seed,
            "backend": args.backend,
            "revision": revision,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "reserve_mib": args.reserve_mib,
            "scope": "independent partitions; no full-population latency or memory claim",
        }
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("postgresql", "mysql", "mariadb"), required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--hands", type=int, default=1000)
    parser.add_argument("--max-hands", type=int, default=1000)
    parser.add_argument("--partition-size", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=920)
    parser.add_argument("--reserve-mib", type=int, default=128)
    parser.add_argument("--require-clean", action="store_true")
    parser.add_argument("--stages", action="store_true")
    parser.add_argument("--worker-start", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--worker-count", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker_start is not None:
        if args.worker_start < 0 or args.worker_count is None or args.worker_count < 1:
            parser.error("invalid worker range")
        with contextlib.redirect_stdout(io.StringIO()):
            result = measure_partition(
                args.backend,
                args.host,
                args.port,
                args.user,
                os.environ.get("FPDB_BENCH_PASSWORD", ""),
                args.worker_start,
                args.worker_count,
                args.seed,
                args.stages,
            )
        print(json.dumps(result, sort_keys=True))
        return
    if not 0 < args.hands <= args.max_hands or args.partition_size < 1 or args.reserve_mib < 0:
        parser.error("invalid population, partition size or reserve")
    run_all(args, lambda row: print(json.dumps(row, sort_keys=True), flush=True))


if __name__ == "__main__":
    main()
