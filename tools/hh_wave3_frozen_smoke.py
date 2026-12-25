"""Exercise the bundled batch launcher from outside a checkout.

Run with `python tools/hh_wave3_frozen_smoke.py --bundle dist/fpdb` after
the normal PyInstaller build. The copied module is removed after the run.
This step checks the stages available in the batch-service PR. A blocked
contributor preview is expected until the remaining policy stages land.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess  # nosec B404  # fixed, direct subprocess dispatch
import sys
import tempfile
from pathlib import Path

_HAND = """PokerStars Hand #900000000901: Tournament #9900000009, $10+$1 USD Hold'em No Limit - Level I (10/20) - 2024/01/15 12:00:00 ET
Table '9900000009 1' 9-max Seat #1 is the button
Seat 1: SmokeAlice (1500 in chips)
Seat 2: SmokeBob (1500 in chips)
SmokeAlice: posts small blind 10
SmokeBob: posts big blind 20
*** HOLE CARDS ***
Dealt to SmokeAlice [Ah Kd]
SmokeAlice: folds
Uncalled bet (10) returned to SmokeBob
SmokeBob collected 20 from pot
SmokeBob: doesn't show hand
*** SUMMARY ***
Total pot 20 | Rake 0
Seat 1: SmokeAlice (button) (small blind) folded before Flop
Seat 2: SmokeBob (big blind) collected (20)

"""


def _wait(job, *, cancel=False):
    from PySide6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timed_out = []

    def timeout():
        timed_out.append(True)
        loop.quit()

    timer.timeout.connect(timeout)
    job.finished.connect(loop.quit)
    job.failed.connect(loop.quit)
    if cancel:
        QTimer.singleShot(0, job.cancel)
    timer.start(120_000)
    if not job.done():
        loop.exec()
    timer.stop()
    if timed_out or not job.done():
        raise AssertionError("worker did not finish")


def _probe_parser(folder, source):
    # Check bundled configuration resources and the dynamically loaded real
    # converter separately from the contributor pipeline's availability.
    from fpdb_3_legacy.hh_batch import engine
    from fpdb_3_legacy.hh_batch.contracts import BatchOptions

    run = engine._Run(BatchOptions(), (source,), folder / "probe", folder / "probe-out", None, None)
    with engine._silenced_logs():
        config = engine._config(folder / "probe-config")
        hands = engine._convert(run, config, "PokerStars", source)
    if len(hands) != 1 or {player[1] for player in hands[0].players} != {"SmokeAlice", "SmokeBob"}:
        raise AssertionError("bundled converter did not parse the synthetic hand")


def _preview(folder, source):
    from fpdb_3_legacy.hh_batch.contracts import BatchOptions, InputStatus
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    job = QtBatchJob.start_preview([source], BatchOptions())
    private = job._session.job.path
    stages = ("identity", "policies", "policy_pokerstars", "integrity")
    present = {name: bool(importlib.util.find_spec(f"fpdb_3_legacy.hh_batch.{name}")) for name in stages}
    try:
        _wait(job)
        preview = job.result()
        if not preview.items or preview.items[0].status is not InputStatus.SUPPORTED:
            raise AssertionError("synthetic input was not recognised")
        if all(present.values()):
            if not preview.report.ready or preview.staging_dir is None:
                raise AssertionError("complete pipeline did not validate")
            published = folder / "published"
            job.save(published)
            copies = list(published.iterdir())
            if len(copies) != 1 or "SmokeAlice" in copies[0].read_text(encoding="utf-8"):
                raise AssertionError("published copy was not masked")
            outcome = "validated_and_saved"
        else:
            # A missing policy must refuse publication at this first series step.
            codes = {finding.code for finding in preview.report.findings}
            expected = set()
            if not present["policies"] or not present["policy_pokerstars"]:
                expected.add("privacy.module_unavailable")
            if not present["identity"]:
                expected.add("identity.module_unavailable")
            if not present["integrity"]:
                expected.add("integrity.module_unavailable")
            if preview.report.ready or not expected <= codes:
                raise AssertionError("missing stages did not block publication")
            outcome = "blocked_as_expected"
    finally:
        job.close()
    if private.exists():
        raise AssertionError("preview cleanup failed")
    return outcome


def _cancel(source):
    from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    cancelled = QtBatchJob.start_preview([source], BatchOptions())
    cancelled_private = cancelled._session.job.path
    try:
        _wait(cancelled, cancel=True)
        try:
            cancelled.result()
        except BatchError as error:
            if error.code != "worker.cancelled":
                raise AssertionError("unexpected cancellation result") from None
        else:
            raise AssertionError("cancelled job returned a result")
    finally:
        cancelled.close()
    if cancelled_private.exists():
        raise AssertionError("cancellation cleanup failed")


def exercise(folder: Path) -> dict:
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication.instance() or QCoreApplication([])
    source = folder / "synthetic history é.txt"
    source.write_text(_HAND, encoding="utf-8")
    original = source.read_bytes()
    _probe_parser(folder, source)
    outcome = _preview(folder, source)
    _cancel(source)
    if source.read_bytes() != original:
        raise AssertionError("source protection failed")
    app.processEvents()
    return {"parser_probe": "passed", "preview": outcome, "cancel": "passed", "cleanup": "passed"}


def run_bundle(bundle: Path) -> int:
    bundle = bundle.resolve()
    executable = bundle / ("fpdb.exe" if os.name == "nt" else "fpdb")
    module = bundle / "_internal" / "hh_wave3_frozen_smoke.py"
    if not executable.is_file() or not module.parent.is_dir() or module.exists():
        raise SystemExit("Expected a fresh PyInstaller onedir bundle")
    shutil.copyfile(__file__, module)
    try:
        with tempfile.TemporaryDirectory(prefix="fpdb-hh-smoke-") as directory:
            root = Path(directory)
            for name in ("data", "tmp", "home"):
                (root / name).mkdir()
            result = root / "result.json"
            env = dict(os.environ)
            for key in ("PYTHONPATH", "PYTHONHOME"):
                env.pop(key, None)
            env.update(
                FPDB_DATA_DIR=str(root / "data"),
                FPDB_HH_SMOKE_ROOT=str(root),
                FPDB_HH_SMOKE_RESULT=str(result),
                HOME=str(root / "home"),
                USERPROFILE=str(root / "home"),
                APPDATA=str(root / "data"),
                LOCALAPPDATA=str(root / "data"),
                XDG_CONFIG_HOME=str(root / "data"),
                XDG_DATA_HOME=str(root / "data"),
                TMPDIR=str(root / "tmp"),
                TEMP=str(root / "tmp"),
                TMP=str(root / "tmp"),
                QT_QPA_PLATFORM="offscreen",
            )
            # The selected bundle is executed directly with fixed dispatcher arguments.
            process = subprocess.run(  # nosec B603  # nosemgrep
                [str(executable), "--run-module", "hh_wave3_frozen_smoke"],
                cwd=root,
                env=env,
                timeout=300,
                check=False,
            )
            if process.returncode or not result.is_file():
                print("Frozen batch smoke failed before producing evidence")
                return 1
            evidence = json.loads(result.read_text(encoding="utf-8"))
            print(json.dumps(evidence, sort_keys=True))
            return 0 if evidence.get("status") == "passed" else 1
    finally:
        module.unlink(missing_ok=True)


def main() -> int:
    if getattr(sys, "frozen", False):
        root = Path(os.environ["FPDB_HH_SMOKE_ROOT"])
        result = Path(os.environ["FPDB_HH_SMOKE_RESULT"])
        try:
            evidence = {"status": "passed", **exercise(root)}
        except Exception as error:  # Never include paths or converter messages.
            evidence = {"status": "failed", "error_type": type(error).__name__}
        result.write_text(json.dumps(evidence), encoding="utf-8")
        return 0 if evidence["status"] == "passed" else 1
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, required=True)
    return run_bundle(parser.parse_args().bundle)


if __name__ == "__main__":
    raise SystemExit(main())
