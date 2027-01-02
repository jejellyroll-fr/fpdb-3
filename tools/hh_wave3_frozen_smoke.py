"""Exercise the bundled batch launcher from outside a checkout.

Run with `python tools/hh_wave3_frozen_smoke.py --bundle dist/fpdb` after
the normal PyInstaller build, or pass `dist/fpdb.app` on macOS. Use a disposable
bundle because the probe temporarily adds a module to its resources.
Requires the complete contributor pipeline to validate and save a copy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess  # nosec B404  # fixed, direct subprocess dispatch
import sys
import tempfile
import time
import zipfile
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
    try:
        _wait(job)
        preview = job.result()
        if not preview.items or preview.items[0].status is not InputStatus.SUPPORTED:
            raise AssertionError("synthetic input was not recognised")
        if not preview.report.ready or preview.staging_dir is None:
            raise AssertionError("complete pipeline did not validate")
        published = folder / "published"
        job.save(published)
        copies = list(published.iterdir())
        if len(copies) != 1:
            raise AssertionError("unexpected published files")
        output = copies[0].read_text(encoding="utf-8")
        if any(value in output for value in ("SmokeAlice", "SmokeBob", "900000000901", "9900000009")):
            raise AssertionError("published copy was not masked")
    finally:
        job.close()
    if private.exists():
        raise AssertionError("preview cleanup failed")
    return "validated_and_saved"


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


def _private_mapping(folder, source):
    """Exercise creation and reuse of a private mapping in the frozen worker."""
    from unittest.mock import patch

    from fpdb_3_legacy.hh_batch.contracts import BatchOptions
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob
    from fpdb_3_legacy.hh_batch.staging import staging_root

    mapping = folder / "private-map.json"
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        env = dict.fromkeys(("TMPDIR", "TEMP", "TMP"), temporary)
        with patch.dict(os.environ, env), patch.object(tempfile, "tempdir", temporary):
            root = staging_root()
            witness = None
            for index in range(2):
                job = QtBatchJob.start_preview([source], BatchOptions(mapping_path=mapping))
                try:
                    _wait(job)
                    preview = job.result()
                    if not preview.report.ready:
                        raise AssertionError("private mapping preview did not validate")
                    names = preview.mapping.get("names", {})
                    if not names or (witness is not None and names.get(witness[0]) != witness[1]):
                        raise AssertionError("private mapping was not reused")
                    job.save(folder / f"mapping-output-{index}")
                finally:
                    job.close()
                if not mapping.is_file() or list(root.glob("job-*")):
                    raise AssertionError("private mapping or worker cleanup failed")
                if index == 0:
                    # A unique saved alias cannot be produced by normal generation.
                    data = json.loads(mapping.read_text(encoding="utf-8"))
                    source_name = next((name for name, alias in data["names"].items() if alias != "Hero"), None)
                    if source_name is None:
                        raise AssertionError("no opponent mapping to verify")
                    witness = (source_name, "Player9876")
                    data["names"][source_name] = witness[1]
                    mapping.write_text(json.dumps(data), encoding="utf-8")


def _publish_checked(job, count, target, hero, expected_names):
    from fpdb_3_legacy.hh_batch.contracts import InputStatus

    _wait(job)
    preview = job.result()
    if len(preview.items) != count or any(item.status is not InputStatus.SUPPORTED for item in preview.items):
        raise AssertionError("multi-file inputs were not recognised")
    if not preview.report.ready or preview.staging_dir is None:
        raise AssertionError("multi-file preview did not validate")
    names = preview.mapping.get("names", {})
    if set(names) != set(expected_names) or names.get(hero) != "Hero" or len(set(names.values())) != len(names):
        raise AssertionError("multi-file mapping crossed batch boundaries or has colliding aliases")
    job.save(target)
    outputs = sorted(target.iterdir())
    if len(outputs) != count:
        raise AssertionError("multi-file publication count differs")
    for output, opponent in zip(outputs, expected_names[1:], strict=True):
        text = output.read_text(encoding="utf-8")
        if any(marker in text for marker in (*expected_names, "90000000091", "990000001")):
            raise AssertionError("multi-file publication was not masked")
        if "Dealt to Hero [" not in text:
            raise AssertionError("multi-file hero alias changed")
        if f"Seat 2: {names[opponent]} " not in text:
            raise AssertionError("multi-file opponent alias does not match the batch mapping")


def _multi_preview(folder):
    """Run independent real workers and publish a multi-file batch."""
    from fpdb_3_legacy.hh_batch.contracts import BatchOptions
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    sources = []
    for index in range(3):
        source = folder / f"multi-{index}.txt"
        hero = "PrivateHero" if index < 2 else "PrivateOtherHero"
        content = (_HAND.replace("SmokeAlice", hero)
                   .replace("SmokeBob", f"PrivateBob{index}")
                   .replace("900000000901", str(900000000910 + index))
                   .replace("9900000009", str(9900000010 + index)))
        source.write_text(content, encoding="utf-8")
        sources.append(source)
    originals = [source.read_bytes() for source in sources]
    jobs = []
    private = []
    try:
        for inputs in (sources[:2], sources[2:]):
            job = QtBatchJob.start_preview(inputs, BatchOptions())
            jobs.append(job)
            private.append(job._session.job.path)
        if private[0] == private[1]:
            raise AssertionError("independent workers share a private directory")
        _publish_checked(jobs[0], 2, folder / "multi-published", "PrivateHero",
                         ("PrivateHero", "PrivateBob0", "PrivateBob1"))
        _publish_checked(jobs[1], 1, folder / "other-published", "PrivateOtherHero",
                         ("PrivateOtherHero", "PrivateBob2"))
    finally:
        for job in jobs:
            job.close()
    if any(path.exists() for path in private):
        raise AssertionError("multi-file cleanup failed")
    if [source.read_bytes() for source in sources] != originals:
        raise AssertionError("multi-file source protection failed")
    return "independent_batches_validated_and_saved"


def _expect_rejected_save(job, target, code):
    from fpdb_3_legacy.hh_batch.contracts import BatchError

    try:
        job.save(target)
    except BatchError as error:
        if error.code != code:
            raise AssertionError("unexpected publication rejection") from None
    else:
        raise AssertionError("unsafe publication succeeded")


def _publication_guards(folder):
    """Exercise rejected publication and retry through the packaged worker."""
    from fpdb_3_legacy.hh_batch.contracts import BatchOptions
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    root = folder / "publication-guards"
    root.mkdir()
    sources = [root / f"input-{i}.txt" for i in range(2)]
    originals = [(_HAND.replace("900000000901", str(900000000920 + i))
                  .replace("SmokeBob", f"SmokeBob{i}")).encode("utf-8") for i in range(2)]
    for source, data in zip(sources, originals, strict=True):
        source.write_bytes(data)
    mapping = root / "private-map.json"
    occupied = root / "occupied"
    occupied.mkdir()
    witness = occupied / "existing.txt"
    witness.write_bytes(b"existing output")
    job = QtBatchJob.start_preview(sources, BatchOptions(mapping_path=mapping))
    private = job._session.job.path
    try:
        _wait(job)
        if not job.result().report.ready:
            raise AssertionError("publication guard preview did not validate")
        _expect_rejected_save(job, occupied, "save.destination_exists")
        sources[1].write_bytes(originals[1] + b"changed")
        _expect_rejected_save(job, root / "changed", "save.source_changed")
        if mapping.exists() or witness.read_bytes() != b"existing output" or (root / "changed").exists():
            raise AssertionError("rejected publication changed existing files")
        sources[1].write_bytes(originals[1])
        job.save(root / "retry")
        if len(list((root / "retry").iterdir())) != 2 or not mapping.is_file():
            raise AssertionError("publication retry failed")
    finally:
        job.close()
    if private.exists() or [source.read_bytes() for source in sources] != originals:
        raise AssertionError("publication guard cleanup or source protection failed")
    return "conflict_change_and_retry_passed"


def _save_outcome(job):
    from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchReport

    _wait(job)
    try:
        report = job.result()
    except BatchError as error:
        return error.code
    if not isinstance(report, BatchReport):
        raise AssertionError("unexpected save result")
    return "saved"


def _concurrent_publication(folder):
    """Race real save workers in the bundle against one destination."""
    from fpdb_3_legacy.hh_batch.contracts import BatchOptions
    from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

    root = folder / "concurrent-publication"
    root.mkdir()
    source = root / "synthetic.txt"
    original = _HAND.encode("utf-8")
    source.write_bytes(original)
    mapping = root / "private-map.json"
    destination = root / "published"
    preview_job = QtBatchJob.start_preview([source], BatchOptions(mapping_path=mapping))
    saves = []
    try:
        _wait(preview_job)
        preview = preview_job.result()
        if not preview.report.ready:
            raise AssertionError("concurrent preview did not validate")
        for _ in range(2):
            saves.append(QtBatchJob.start_save(preview, destination))
        outcomes = [_save_outcome(job) for job in saves]
        if sorted(outcomes) != ["save.destination_exists", "saved"]:
            raise AssertionError("concurrent publication did not select one winner")
        copies = list(destination.iterdir())
        if len(copies) != 1 or not mapping.is_file():
            raise AssertionError("concurrent publication was incomplete")
        saved_names = json.loads(mapping.read_text(encoding="utf-8")).get("names")
        if not saved_names or saved_names != preview.mapping.get("names"):
            raise AssertionError("concurrent publication changed the private mapping")
        text = copies[0].read_text(encoding="utf-8")
        if any(value in text for value in ("SmokeAlice", "SmokeBob", "900000000901", "9900000009")):
            raise AssertionError("concurrent publication was not masked")
    finally:
        for job in saves:
            job.close()
        preview_job.close()
    if source.read_bytes() != original:
        raise AssertionError("concurrent publication changed the source")
    return "one_winner_and_private_mapping_preserved"


def _crash_owner(folder):
    """Start a real worker and announce its first progress before being killed."""
    from fpdb_3_legacy.hh_batch.client import BatchJob
    from fpdb_3_legacy.hh_batch.contracts import BatchOptions

    source = folder / "large-synthetic.txt"
    source.write_text(
        "".join(_HAND.replace("900000000901", str(900000001000 + i)) for i in range(5000)),
        encoding="utf-8",
    )
    job = BatchJob.start_preview([source], BatchOptions())
    deadline = time.monotonic() + 120
    try:
        while time.monotonic() < deadline:
            if job.poll() and job._process.poll() is None:
                ready = folder / "ready.tmp"
                ready.write_text(json.dumps({"job": str(job._session.job.path)}), encoding="utf-8")
                ready.replace(folder / "ready.json")
                # The parent kills this process while the worker is active.
                time.sleep(120)
                return 1
            if job.done():
                return 1
            time.sleep(0.01)
        return 1
    finally:
        job.close()


def _archive_owner(folder, boundary):
    """Interrupt the real archive handoff at either side of publication."""
    from fpdb_3_legacy.hh_batch import client, staging, worker
    from fpdb_3_legacy.hh_batch.contracts import PackageResult

    target = folder / "handoff.zip"
    job = staging.create_job()
    session = client.Session(job)
    session._archive = target
    directory = staging.make_partial_dir(job.stage, target)
    archive = directory / "worker.zip"
    with zipfile.ZipFile(archive, "w") as stream:
        stream.writestr("history.txt", "synthetic reviewed history")
    session._partial_archive = archive
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (folder / "witness.json").write_text(json.dumps({
        "job": str(job.path), "partial": str(directory), "digest": digest,
    }), encoding="utf-8")
    publish = staging.publish_file

    def interrupted(source, destination):
        if boundary == "before_publish":
            os._exit(77)
        publish(source, destination)
        if boundary == "after_publish":
            os._exit(77)

    staging.publish_file = interrupted
    data = json.dumps(worker.package_to_json(PackageResult(target, archive_sha256=digest))).encode()
    session._collect_archive(data)
    session.release()
    return 0


def _archive_recovery(folder):
    """Check both crash boundaries, orphan cleanup and a fresh retry."""
    from unittest.mock import patch

    from fpdb_3_legacy.hh_batch import staging

    root = folder / "archive-recovery"
    root.mkdir()
    temporary = root / "tmp"
    temporary.mkdir()
    env = dict(os.environ)
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(temporary)))
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--run-module", "hh_wave3_frozen_smoke"]
    else:
        command = [sys.executable, "-m", "tools.hh_wave3_frozen_smoke"]
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    with patch.dict(os.environ, dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(temporary))), \
            patch.object(tempfile, "tempdir", str(temporary)):
        for boundary in ("before_publish", "after_publish"):
            _archive_case(command, env, root / boundary, boundary, staging)
    return "both_boundaries_cleaned_and_retry_passed"


def _archive_case(command, env, case, boundary, staging):
    case.mkdir()
    child_env = dict(env, FPDB_HH_SMOKE_ARCHIVE=str(case), FPDB_HH_SMOKE_BOUNDARY=boundary)

    def run():
        return subprocess.run(command, cwd=case, env=child_env, timeout=120, check=False,  # nosec B603  # nosemgrep
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)

    if run().returncode != 77:
        raise AssertionError("archive interruption was not reached")
    witness = json.loads((case / "witness.json").read_text(encoding="utf-8"))
    job, partial = Path(witness["job"]), Path(witness["partial"])
    destination = case / "handoff.zip"
    if not job.is_dir() or not partial.is_dir() or destination.exists() != (boundary == "after_publish"):
        raise AssertionError("archive interruption state differs")
    staging.sweep_stale()
    if job.exists() or staging.lock_path(job).exists() or partial.exists():
        raise AssertionError("archive orphan cleanup failed")
    if list(case.glob(staging.PARTIAL_PREFIX + "partial-*")):
        raise AssertionError("archive verified copy was retained")
    if boundary == "after_publish":
        if hashlib.sha256(destination.read_bytes()).hexdigest() != witness["digest"]:
            raise AssertionError("published archive changed during cleanup")
    else:
        child_env["FPDB_HH_SMOKE_BOUNDARY"] = "complete"
        if run().returncode or not destination.is_file():
            raise AssertionError("archive retry failed")
    with zipfile.ZipFile(destination) as archive:
        if archive.read("history.txt") != b"synthetic reviewed history":
            raise AssertionError("archive content changed")


def _crash_recovery(folder):
    """Verify a killed owner leaves no private worker staging behind."""
    from fpdb_3_legacy.hh_batch.staging import lock_path

    root = folder / "crash-check"
    root.mkdir()
    temporary = root / "tmp"
    temporary.mkdir()
    env = dict(os.environ)
    env.update(
        FPDB_HH_SMOKE_OWNER=str(root),
        TMPDIR=str(temporary),
        TEMP=str(temporary),
        TMP=str(temporary),
    )
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--run-module", "hh_wave3_frozen_smoke"]
    else:
        command = [sys.executable, "-m", "tools.hh_wave3_frozen_smoke"]
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    with subprocess.Popen(  # nosec B603  # nosemgrep
        command, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ) as owner:
        try:
            ready = root / "ready.json"
            deadline = time.monotonic() + 150
            while not ready.is_file():
                if owner.poll() is not None or time.monotonic() >= deadline:
                    raise AssertionError("crash owner did not reach worker progress")
                time.sleep(0.02)
            job_dir = Path(json.loads(ready.read_text(encoding="utf-8"))["job"])
            if not job_dir.is_dir() or root.resolve() not in job_dir.resolve().parents:
                raise AssertionError("crash worker did not use private staging")
            original = hashlib.sha256((root / "large-synthetic.txt").read_bytes()).digest()
            owner.kill()
            owner.wait(timeout=20)
            deadline = time.monotonic() + 90
            while job_dir.exists() or lock_path(job_dir).exists():
                if time.monotonic() >= deadline:
                    raise AssertionError("crash worker retained private staging")
                time.sleep(0.05)
            if hashlib.sha256((root / "large-synthetic.txt").read_bytes()).digest() != original:
                raise AssertionError("crash recovery changed the source")
            return "owner_killed_and_staging_removed"
        finally:
            if owner.poll() is None:
                owner.kill()
            owner.wait(timeout=20)


def exercise(folder: Path) -> dict:
    from PySide6.QtCore import QCoreApplication

    platform = os.environ.get("FPDB_FROZEN_PROBE_QPA")
    if platform:
        from PySide6.QtWidgets import QApplication

        from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog

        app = QApplication.instance() or QApplication([])
        if app.platformName() != platform:
            raise AssertionError("unexpected Qt platform")
        app.setQuitOnLastWindowClosed(False)
        window = HandHistoryBatchDialog()
        window.show()
        app.processEvents()
        if not window.isVisible():
            raise AssertionError("Qt window did not become visible")
        window.close()
    else:
        app = QCoreApplication.instance() or QCoreApplication([])
    source = folder / "synthetic history é.txt"
    source.write_text(_HAND, encoding="utf-8")
    original = source.read_bytes()
    _probe_parser(folder, source)
    outcome = _preview(folder, source)
    _cancel(source)
    multi = _multi_preview(folder)
    guards = _publication_guards(folder)
    concurrent = _concurrent_publication(folder)
    _private_mapping(folder, source)
    crash = _crash_recovery(folder)
    archive = _archive_recovery(folder)
    if source.read_bytes() != original:
        raise AssertionError("source protection failed")
    app.processEvents()
    return {**({"qt_platform": platform, "dialog": "visible"} if platform else {}),
            "parser_probe": "passed", "preview": outcome, "multifile": multi, "publication_guards": guards,
            "concurrent_publication": concurrent, "cancel": "passed",
            "private_mapping": "created_and_reused", "crash_recovery": crash,
            "archive_recovery": archive, "cleanup": "passed"}


def bundle_paths(bundle: Path) -> tuple[Path, Path]:
    from tools.frozen_probe_runner import bundle_paths as paths

    return paths(bundle, Path(__file__).name)


def run_bundle(bundle: Path, *, probe_source: Path | None = None) -> int:
    from tools.frozen_probe_runner import run_bundle as run_probe

    return run_probe(bundle, probe_source=probe_source or Path(__file__))


def main() -> int:
    if archive := os.environ.get("FPDB_HH_SMOKE_ARCHIVE"):
        return _archive_owner(Path(archive), os.environ["FPDB_HH_SMOKE_BOUNDARY"])
    if owner := os.environ.get("FPDB_HH_SMOKE_OWNER"):
        return _crash_owner(Path(owner))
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
