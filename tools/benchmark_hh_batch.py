#!/usr/bin/env python3
"""Measure the batch anonymizer on synthetic hands (#1625).

One preview per size, on the real worker process, driven as the window drives
it: durations per stage, throughput, peak memory of the worker, the longest
stall of the Qt event loop, the size of the private copies and the time a
cancellation takes. Nothing is read from a real hand history.

Usage::

    QT_QPA_PLATFORM=offscreen python tools/benchmark_hh_batch.py 100 1000 10000 --json out.json
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess  # nosec B404
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

HANDS_PER_FILE = 1000
TICK_MS = 20


def _write_hands(folder: Path, count: int) -> int:
    """``count`` distinct hands of one synthetic tournament, in files of a thousand."""
    from helpers import hh_synthetic as synthetic

    shapes = (
        (synthetic.HAND_IDS[0], synthetic.STUD_HI_HAND),
        (synthetic.HAND_IDS[1], synthetic.HOLDEM_HAND),
        (synthetic.HAND_IDS[2], synthetic.OMAHA_HILO_HAND),
    )
    size = 0
    for first in range(0, count, HANDS_PER_FILE):
        hands = []
        for number in range(first, min(first + HANDS_PER_FILE, count)):
            hand_id, text = shapes[number % len(shapes)]
            hands.append(text.replace(hand_id, str(910_000_000_000 + number)))
        path = folder / f"HH20240115 T{synthetic.TOURNAMENT_ID} part {first // HANDS_PER_FILE:04d}.txt"
        path.write_text("\n\n\n".join(hands) + "\n\n\n", encoding="utf-8")
        size += path.stat().st_size
    return size


def _worker_peak_mib() -> float:
    import resource

    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return peak / (1024 * 1024 if sys.platform == "darwin" else 1024)


def _run(app: object, paths: list[Path], cancel_at: float | None) -> dict:
    """One preview; ``cancel_at`` is the fraction of the files after which to cancel."""
    from PySide6.QtCore import QEventLoop, QTimer

    from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    loop = QEventLoop()
    stages: dict[str, list[float]] = {}
    ticks = [time.perf_counter()]
    stall = [0.0]
    cancelled_at = [0.0]

    def tick() -> None:
        now = time.perf_counter()
        stall[0] = max(stall[0], now - ticks[0] - TICK_MS / 1000)
        ticks[0] = now

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(TICK_MS)

    started = time.perf_counter()
    job = QtBatchJob.start_preview(paths, BatchOptions())

    def progressed() -> None:
        now = time.perf_counter() - started
        for event in job.poll():
            stages.setdefault(event.stage, [now, now])[1] = now
            if cancel_at is not None and not cancelled_at[0] and event.done >= max(1, event.total * cancel_at):
                cancelled_at[0] = time.perf_counter()
                job.cancel()

    job.progressed.connect(progressed)
    job.finished.connect(loop.quit)
    job.failed.connect(lambda _code: loop.quit())
    loop.exec()
    ended = time.perf_counter()
    timer.stop()

    measured: dict = {
        "seconds": round(ended - started, 3),
        "stage_seconds": {name: round(last - first, 3) for name, (first, last) in stages.items()},
        "longest_ui_stall_ms": round(stall[0] * 1000, 1),
    }
    if cancel_at is not None:
        measured["cancel_latency_seconds"] = round(ended - cancelled_at[0], 3) if cancelled_at[0] else None
    try:
        result = job.result()
        report = result.report
        measured["ready"] = report.ready
        measured["cancelled"] = report.cancelled
        measured["validated_hands"] = sum(file.hands for file in report.files)
        if result.staging_dir.exists():
            measured["private_copy_bytes"] = sum(p.stat().st_size for p in result.staging_dir.rglob("*") if p.is_file())
    except BatchError as error:
        measured["error"] = error.code
    finally:
        job.close()
    app.processEvents()  # type: ignore[attr-defined]
    return measured


def measure(count: int, *, cancel: bool) -> dict:
    """One size, in this process (run through :func:`main` for a clean peak)."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(prefix="hh-bench-") as folder:
        source = Path(folder)
        size = _write_hands(source, count)
        measured = {"hands": count, "source_bytes": size, **_run(app, [source], 0.3 if cancel else None)}
        measured["worker_peak_mib"] = round(_worker_peak_mib(), 1)
        if not cancel:
            measured["hands_per_second"] = round(count / measured["seconds"], 1)
        return measured


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sizes", type=int, nargs="+", help="numbers of hands")
    parser.add_argument("--json", type=Path, help="also write the measurements here")
    parser.add_argument("--one", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--cancel", action="store_true", help=argparse.SUPPRESS)
    arguments = parser.parse_args()

    if arguments.one:
        sys.stdout.write("RESULT " + json.dumps(measure(arguments.sizes[0], cancel=arguments.cancel)) + "\n")
        return 0

    runs = []
    for count in arguments.sizes:
        for extra in ([], ["--cancel"]):
            # A process per run, so that one run's memory peak does not hide the next's.
            command = [sys.executable, __file__, str(count), "--one", *extra]
            output = subprocess.run(command, capture_output=True, text=True, check=True).stdout  # noqa: S603  # nosec B603  # nosemgrep
            line = next(line for line in output.splitlines() if line.startswith("RESULT "))
            runs.append(json.loads(line.removeprefix("RESULT ")))
            sys.stdout.write(json.dumps(runs[-1]) + "\n")
            sys.stdout.flush()
    result = {"platform": platform.platform(), "python": platform.python_version(), "runs": runs}
    if arguments.json:
        arguments.json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
