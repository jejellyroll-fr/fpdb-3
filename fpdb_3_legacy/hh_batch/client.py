"""The GUI side of a bulk anonymization job (#1626).

Each :class:`BatchJob` runs one worker process in its own private directory.
Poll it from the event loop (:meth:`BatchJob.poll`, :meth:`BatchJob.done`), then
read :meth:`BatchJob.result`. A preview job keeps its staged files until
:meth:`BatchJob.close`, so it can be saved and then packaged. Nothing here
imports a converter.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from fpdb_3_legacy.hh_batch import staging, worker
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    BatchReport,
    PackageResult,
    PreviewResult,
    Progress,
    Selection,
)
from fpdb_3_legacy.subprocess_launch import python_module_command

# How long a cancelled worker has to stop by itself before it is killed.
CANCEL_GRACE_SECONDS = 2.0

_open_jobs: set[BatchJob] = set()


def _worker_command(job_dir: Path) -> list[str]:
    return python_module_command(worker.MODULE, str(job_dir))


def _worker_environment(job: staging.Job) -> dict[str, str]:
    environment = dict(os.environ)
    environment["FPDB_DATA_DIR"] = str(job.data)
    environment["FPDB_HUD_NOTIFY"] = "0"
    environment["TMPDIR"] = environment["TEMP"] = environment["TMP"] = str(job.tmp)
    if not getattr(sys, "frozen", False):
        inherited = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = str(staging.REPO) + (os.pathsep + inherited if inherited else "")
    return environment


class BatchJob:
    """One preview or one package build. Not thread-safe: drive it from one thread."""

    def __init__(self, job: staging.Job) -> None:
        self._job = job
        self._process: subprocess.Popen[bytes] | None = None
        self._timer: threading.Timer | None = None
        self._cancelled = False
        self._finished = False
        self._closed = False
        self._result: PreviewResult | PackageResult | None = None
        self._error: BatchError | None = None
        self._progress_offset = 0
        # Where a finished archive goes; None for a preview.
        self._archive: Path | None = None
        self._partial_archive: Path | None = None
        _open_jobs.add(self)

    # -- starting ---------------------------------------------------------

    @classmethod
    def start_preview(cls, paths: Iterable[Path], options: BatchOptions) -> BatchJob:
        """Scan and rewrite ``paths`` into private staging."""
        selected = [Path(path).absolute() for path in paths]
        self = cls(staging.create_job())
        with self._starting():
            staging.record_inputs(self._job.stage, selected)
            self._launch(
                {
                    "kind": "preview",
                    "paths": [str(path) for path in selected],
                    "options": worker.options_to_json(options),
                }
            )
        return self

    @classmethod
    def start_package(
        cls,
        preview: PreviewResult,
        selections: Sequence[Selection],
        destination_zip: Path,
        *,
        descriptors: dict | None = None,
    ) -> BatchJob:
        """Build the archive of a reviewed preview, whose job must still be open."""
        destination = staging.check_destination(preview, destination_zip)
        self = cls(staging.create_job())
        with self._starting():
            self._archive = destination
            self._partial_archive = staging.make_partial_dir(self._job.stage, destination) / destination.name
            self._launch(
                {
                    "kind": "package",
                    "preview": worker.preview_to_json(preview),
                    "staging_dir": str(preview.staging_dir),
                    "selections": [worker.selection_to_json(selection) for selection in selections],
                    "archive": str(self._partial_archive),
                    "descriptors": descriptors,
                }
            )
        return self

    @contextlib.contextmanager
    def _starting(self) -> Iterator[None]:
        try:
            yield
        except BatchError:
            self.close()
            raise
        except Exception:  # an OSError or an unserialisable argument: no detail leaves
            self.close()
            raise BatchError("worker.start_failed") from None

    def _launch(self, request: dict[str, Any]) -> None:
        staging.write_private(self._job.path / worker.REQUEST, json.dumps(request).encode("ascii"))
        self._process = subprocess.Popen(
            _worker_command(self._job.path),
            cwd=self._job.path,
            env=_worker_environment(self._job),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    # -- following --------------------------------------------------------

    def poll(self) -> list[Progress]:
        """The progress reported since the last call."""
        if self._closed:
            return []
        try:
            with (self._job.path / worker.PROGRESS).open("rb") as handle:
                handle.seek(self._progress_offset)
                data = handle.read()
        except OSError:
            return []
        complete = data[: data.rfind(b"\n") + 1]
        self._progress_offset += len(complete)
        return [Progress(**json.loads(line)) for line in complete.splitlines()]

    def done(self) -> bool:
        if not self._finished and self._process is not None and self._process.poll() is not None:
            self._finish()
        return self._finished

    def result(self, timeout: float | None = None) -> PreviewResult | PackageResult:
        """What the job produced. It waits, so a GUI calls this after :meth:`done`."""
        if not self._finished and self._process is not None:
            try:
                self._process.wait(timeout)
            except subprocess.TimeoutExpired:
                raise BatchError("worker.still_running") from None
            self._finish()
        if self._error is not None:
            raise self._error
        if self._result is None:
            raise BatchError("worker.closed")
        return self._result

    def _finish(self) -> None:
        assert self._process is not None
        self._finished = True
        self._stop_timer()
        result_file = self._job.path / worker.RESULT
        try:
            if self._cancelled:
                raise BatchError("worker.cancelled")
            if not result_file.exists():
                raise BatchError("worker.crashed", exit=self._process.returncode)
            payload = json.loads(result_file.read_bytes())
            result_file.unlink()  # it holds the private mapping
            if not payload["ok"]:
                raise BatchError(payload["code"], **payload["params"])
            self._result = self._collect(payload["result"])
        except BatchError as error:
            self._error = error
        except Exception:  # a truncated or foreign result; its content stays here
            self._error = BatchError("worker.bad_result")
        # Nothing to review or keep after a failure; an archive is already out.
        if self._error is not None or self._archive is not None:
            self._release()

    def _collect(self, data: dict[str, Any]) -> PreviewResult | PackageResult:
        if self._archive is None:
            return worker.preview_from_json(data, self._job.stage)
        assert self._partial_archive is not None
        result = worker.package_from_json(data)
        if not self._partial_archive.is_file():
            raise BatchError("worker.bad_result")
        staging.publish_file(self._partial_archive, self._archive)
        return replace(result, path=self._archive)

    # -- ending -----------------------------------------------------------

    def cancel(self) -> None:
        """Ask the worker to stop, and kill it if it has not after a moment. Never blocks."""
        if self._finished or self._process is None or self._cancelled:
            return
        self._cancelled = True
        with contextlib.suppress(OSError):
            (self._job.path / worker.CANCEL).touch()
        self._timer = threading.Timer(CANCEL_GRACE_SECONDS, self._process.kill)
        self._timer.daemon = True
        self._timer.start()

    def save(self, destination: Path) -> BatchReport:
        """Publish the reviewed preview. Synchronous: it hashes and copies every file."""
        preview = self.result()
        if self._closed:
            raise BatchError("worker.closed")
        if not isinstance(preview, PreviewResult):
            raise BatchError("save.not_ready")
        return staging.commit(preview, Path(destination))

    def close(self) -> None:
        """Stop the worker if it still runs and remove everything private."""
        if self._closed:
            return
        if not self._finished and self._process is not None:
            self.cancel()
            try:
                self._process.wait(CANCEL_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
            self._finish()
        self._closed = True
        self._result = None
        self._stop_timer()
        self._release()

    def _stop_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _release(self) -> None:
        self._job.release()  # also removes the partial archive, journaled in it
        _open_jobs.discard(self)

    def __enter__(self) -> BatchJob:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


@atexit.register
def close_all() -> None:
    """Remove the private files of every job still open when the application exits."""
    for job in list(_open_jobs):
        job.close()
