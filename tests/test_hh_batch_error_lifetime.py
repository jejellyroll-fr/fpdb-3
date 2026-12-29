"""Private parser diagnostics and session lifetime through the real worker (#1646)."""

import subprocess
import sys
import time

import pytest

from fpdb_3_legacy.hh_batch import client, staging
from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, FileState
from tests.helpers.hh_synthetic import HOLDEM_HAND

# Install a failing converter only after the worker has silenced its streams.
# The production conversion, report, protocol and process boundaries stay active.
_WORKER = """
import logging, os, sys, time
from pathlib import Path
from fpdb_3_legacy.hh_batch import worker
original = worker._run
def run(*args, **kwargs):
    from fpdb_3_legacy.hh_batch import engine
    from fpdb_3_legacy import parser_registry
    class Broken:
        numErrors = 1
        numPartial = 1
        numSkipped = 0
        def __init__(self, **options):
            self.path = options['in_path']
        def start(self):
            secret = Path(self.path).read_text() + ' SYNTH_PRIVATE_EXCEPTION'
            print(secret, flush=True)
            print(secret, file=sys.stderr, flush=True)
            os.write(1, secret.encode())
            os.write(2, secret.encode())
            logging.error(secret)
            mode = os.environ['HH_ERROR_MODE']
            if mode == 'crash':
                os._exit(23)
            if mode == 'cancel':
                Path(os.environ['HH_ERROR_READY']).touch()
                while True:
                    self.cooperative_checkpoint()
                    time.sleep(0.01)
            if mode == 'fail':
                raise RuntimeError(secret)
        def getProcessedHands(self):
            return []
    convert = engine._convert
    def broken_convert(*args, **kwargs):
        lookup = parser_registry.get_parser_class
        parser_registry.get_parser_class = lambda _room: Broken
        try:
            return convert(*args, **kwargs)
        finally:
            parser_registry.get_parser_class = lookup
    engine._convert = broken_convert
    return original(*args, **kwargs)
worker._run = run
raise SystemExit(worker.main())
"""

MARKERS = ("SYNTH_PRIVATE_FILENAME", "SYNTH_PRIVATE_HAND_TEXT", "SYNTH_PRIVATE_EXCEPTION")


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "SYNTH_PRIVATE_FILENAME.txt"
    path.write_text(HOLDEM_HAND.replace("Alice", "SYNTH_PRIVATE_HAND_TEXT"), encoding="utf-8")
    return path


def _command():
    return [sys.executable, "-c", _WORKER]


@pytest.mark.parametrize("mode", ["fail", "partial", "crash"])
def test_worker_streams_and_report_redact_parser_details(source, monkeypatch, mode, caplog):
    monkeypatch.setenv("HH_ERROR_MODE", mode)
    session = client.Session.preview([source], BatchOptions())
    try:
        process = subprocess.run(  # nosec B603  # fixed test worker
            _command(),
            input=session.request,
            capture_output=True,
            env=session.environment(),
            cwd=staging.REPO,
            timeout=30,
            check=False,
        )
        wire = process.stdout + process.stderr
        assert all(marker.encode() not in wire for marker in MARKERS)
        session.feed(process.stdout)
        session.finish(process.returncode, crashed=process.returncode < 0)
        if mode == "crash":
            with pytest.raises(BatchError, match="worker.crashed") as error:
                session.outcome()
            assert all(marker not in str(error.value) for marker in MARKERS)
        else:
            result = session.outcome()
            assert result.report.files[0].state is FileState.REJECTED, [
                finding.code for finding in result.report.files[0].findings
            ]
            assert "integrity.converter_" in repr(result.report)
            assert all(marker not in repr(result.report) for marker in MARKERS)
    finally:
        session.release()
    assert not session.job.path.exists()
    assert session.request == b""
    assert session._result is None
    assert all(marker not in caplog.text for marker in MARKERS)


def test_failed_cancelled_and_successful_jobs_release_private_state(source, tmp_path, monkeypatch):
    ready = tmp_path / "ready"
    monkeypatch.setenv("HH_ERROR_READY", str(ready))
    for mode in ("fail", "cancel", "success"):
        monkeypatch.setenv("HH_ERROR_MODE", mode)
        with monkeypatch.context() as patched:
            if mode != "success":
                patched.setattr(client, "_worker_command", _command)
            with client.BatchJob.start_preview([source], BatchOptions()) as job:
                if mode == "cancel":
                    deadline = time.monotonic() + 30
                    while not ready.exists() and not job.done():
                        assert time.monotonic() < deadline
                        time.sleep(0.01)
                    assert ready.exists()
                    job.cancel()
                    with pytest.raises(BatchError, match="worker.cancelled"):
                        job.result(30)
                else:
                    result = job.result(30)
                    assert result.report.files[0].state is (
                        FileState.REJECTED if mode == "fail" else FileState.VALIDATED
                    ), result.report
                session = job._session
            assert not session.job.path.exists()
            assert session.request == b""
            assert session._result is None
            assert session._package_preview is None
