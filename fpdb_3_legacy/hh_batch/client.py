"""The application side of a bulk anonymization job (#1626), without Qt.

:class:`Session` holds everything that does not depend on how the worker
process is driven: its private directory, the request, the protocol messages,
the result and publication. :class:`BatchJob` drives it with ``subprocess``;
the desktop uses :class:`~fpdb_3_legacy.hh_batch.qt_job.QtBatchJob`, which
offers the same operations over ``QProcess``. A preview job keeps its staged
files until ``close``, so it can be saved and then packaged. Nothing here
imports a converter.
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import json
import os
import stat
import subprocess  # nosec B404
import sys
import threading
from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from fpdb_3_legacy.hh_batch import protocol, provisional, staging, worker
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

_open_jobs: set[Any] = set()  # everything with a close(), for the exit hook


def _worker_command() -> list[str]:
    return python_module_command(worker.MODULE)  # nothing private on a command line


def _worker_environment(job: staging.Job) -> dict[str, str]:
    environment = dict(os.environ)
    environment["FPDB_DATA_DIR"] = str(job.data)
    environment["FPDB_HUD_NOTIFY"] = "0"
    environment["TMPDIR"] = environment["TEMP"] = environment["TMP"] = str(job.tmp)
    if not getattr(sys, "frozen", False):
        inherited = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = str(staging.REPO) + (os.pathsep + inherited if inherited else "")
    return environment


def _check_save_acknowledgement(data: bytes) -> None:
    acknowledgement = json.loads(data)
    if (
        not isinstance(acknowledgement, dict)
        or set(acknowledgement) != {"saved"}
        or acknowledgement["saved"] is not True
    ):
        raise BatchError("worker.bad_result")


class Session:  # pylint: disable=too-many-instance-attributes
    """One job, whatever drives its process. Call :meth:`release` when done."""

    def __init__(self, job: staging.Job) -> None:
        self.job = job
        self.request = b""
        self.cancelled = False
        self.broken = False  # the worker sent something that is not the protocol
        self.finished = False
        self.closed = False
        self.error: BatchError | None = None
        self._result: PreviewResult | PackageResult | BatchReport | None = None
        self._save_report: BatchReport | None = None
        self._lines = protocol.Lines(protocol.MAX_STATUS_LINE)
        self._progress: deque[Progress] = deque()
        self._final: dict[str, Any] | None = None
        # Where a finished archive goes; None for a preview.
        self._package_preview: PreviewResult | None = None
        self._archive: Path | None = None
        self._partial_archive: Path | None = None

    # -- preparing --------------------------------------------------------

    @classmethod
    def preview(cls, paths: Iterable[Path], options: BatchOptions, *, reuse: provisional.Reuse | None = None) -> Session:
        """Scan and rewrite ``paths`` into private staging."""
        selected = [Path(path).absolute() for path in paths]
        session = cls(staging.create_job())
        with session._preparing():
            staging.record_inputs(session.job.stage, selected)
            session._ask(
                kind="preview", paths=[str(path) for path in selected], options=worker.options_to_json(options),
                reuse=provisional.to_json(reuse) if reuse is not None else None,
            )
        return session

    @classmethod
    def package(
        cls,
        preview: PreviewResult,
        selections: Sequence[Selection],
        destination_zip: Path,
        *,
        descriptors: dict | None = None,
    ) -> Session:
        """Build the archive of a reviewed preview, whose job must still be open."""
        destination = staging.check_destination(preview, destination_zip)
        session = cls(staging.create_job())
        with session._preparing():
            session._archive = destination
            session._package_preview = preview
            session._partial_archive = staging.make_partial_dir(session.job.stage, destination) / destination.name
            session._ask(
                kind="package",
                preview=worker.preview_to_json(preview),
                staging_dir=str(preview.staging_dir),
                selections=[worker.selection_to_json(selection) for selection in selections],
                archive=str(session._partial_archive),
                descriptors=descriptors,
            )
        return session

    @classmethod
    def start_save(cls, preview: PreviewResult, destination: Path) -> Session:
        """Ask a worker to recheck and publish a reviewed preview."""
        session = cls(staging.create_job())
        with session._preparing():
            if preview.staging_dir is None:
                raise BatchError("save.staging_invalid")
            session._save_report = preview.report
            session._ask(
                kind="save",
                preview=worker.preview_to_json(preview),
                staging_dir=str(preview.staging_dir),
                destination=str(Path(destination).absolute()),
            )
        return session

    @contextlib.contextmanager
    def _preparing(self) -> Iterator[None]:
        try:
            yield
        except BatchError:
            self.release()
            raise
        except Exception:  # an OSError or an unserialisable argument: no detail leaves
            self.release()
            raise BatchError("worker.start_failed") from None

    def _ask(self, **request: Any) -> None:
        self.request = protocol.encode(self.job.path.name, "request", job_dir=str(self.job.path), **request)

    def environment(self) -> dict[str, str]:
        """The child's environment; the parent's own is left untouched."""
        return _worker_environment(self.job)

    def cancel_message(self) -> bytes:
        return protocol.encode(self.job.path.name, "cancel")

    # -- following --------------------------------------------------------

    def feed(self, data: bytes) -> None:
        """Take what the worker wrote, in whatever fragments it arrived."""
        if self.broken:
            return
        try:
            for line in self._lines.feed(data):
                message = protocol.decode(line, self.job.path.name)
                if self._final is not None or message["type"] == "cancel":
                    raise protocol.ProtocolError
                if message["type"] == "progress":
                    self._progress.append(
                        Progress(message["phase"], message["done"], message["total"], message["file_ordinal"])
                    )
                else:
                    self._final = message
        except protocol.ProtocolError:
            self.broken = True

    def poll(self) -> list[Progress]:
        """The progress reported since the last call."""
        events = []
        while self._progress:
            events.append(self._progress.popleft())
        return events

    def finish(self, exit_code: int, *, crashed: bool = False) -> None:
        """The process is over. A result needs a final message AND a clean exit."""
        if self.finished:
            return
        try:
            self._result = self._collect(exit_code, crashed=crashed)
        except BatchError as error:
            self.error = error.with_traceback(None)
        except Exception:  # an unreadable or foreign result; its content stays here
            self.error = BatchError("worker.bad_result")
        if self.error is not None and self._save_report is not None and staging.publication_committed(self.job.stage):
            self.error = BatchError("save.commit_uncertain")
        # Nothing to review or keep after a failure; an archive is already out.
        if self.error is not None or self._archive is not None or self._save_report is not None:
            self._release_job()
        self.finished = True

    def fail(self, code: str) -> None:
        if not self.finished:
            self.error = BatchError(code)
            self.finished = True
            self._release_job()

    def _release_job(self) -> None:
        try:
            self.job.release()
        except BatchError as error:
            self.error = error.with_traceback(None)

    def _collect(self, exit_code: int, *, crashed: bool) -> PreviewResult | PackageResult | BatchReport:
        # A save that reached its commit point may complete just as cancellation
        # arrives. Accept only its valid result and clean exit in that case.
        if self.cancelled and self._save_report is None:
            raise BatchError("worker.cancelled")
        if self.broken:
            raise BatchError("worker.protocol")
        final = self._final
        if final is not None and final["type"] == "failed":
            raise BatchError(final["code"], **final["params"])
        if crashed or exit_code != 0:
            if self.cancelled:
                raise BatchError("worker.cancelled")
            raise BatchError("worker.crashed", exit=exit_code)
        if final is None or self._lines.pending:  # the stream ended too early
            raise BatchError("worker.protocol")
        result_file = self.job.path / worker.RESULT
        data = result_file.read_bytes()
        result_file.unlink()  # it holds the private mapping
        if hashlib.sha256(data).hexdigest() != final["digest"]:
            raise BatchError("worker.bad_result")
        if self._save_report is not None:
            _check_save_acknowledgement(data)
            return self._save_report
        if self._archive is None:
            return worker.preview_from_json(json.loads(data), self.job.stage)
        return self._collect_archive(data)

    def _collect_archive(self, data: bytes) -> PackageResult:
        try:
            return self._publish_archive(data)
        finally:
            # The worker has exited. Reclaim both journaled copies immediately,
            # even if validation or publication failed.
            if not staging.clear_partials(self.job.stage):
                raise BatchError("worker.cleanup_failed")

    def _publish_archive(self, data: bytes) -> PackageResult:
        assert self._archive is not None  # nosec B101
        assert self._partial_archive is not None  # nosec B101
        result = worker.package_from_json(json.loads(data))
        if not self._partial_archive.is_file():
            raise BatchError("worker.bad_result")
        try:
            if not stat.S_ISREG(self._partial_archive.lstat().st_mode):
                raise BatchError("package.archive_invalid")
            snapshot = self._partial_archive.read_bytes()
            digest = hashlib.sha256(snapshot).hexdigest()
        except OSError:
            raise BatchError("package.archive_invalid") from None
        if not result.archive_sha256 or digest != result.archive_sha256:
            raise BatchError("package.archive_invalid")
        if self._package_preview is not None:
            staging.check_sources(self._package_preview)
            staging.read_validated_outputs(self._package_preview)
            staging.check_destination(self._package_preview, self._archive)
        # Publish only the bytes whose digest was checked. The worker's path
        # may be replaced after it has been read.
        try:
            # Journal the verified copy as well as the worker's archive, so
            # an interrupted publication can reclaim both private directories.
            directory = staging.make_partial_dir(self.job.stage, self._archive)
            verified = directory / "archive.zip"
            staging.write_private(verified, snapshot)
            staging.publish_file(verified, self._archive)
        except OSError:
            raise BatchError("save.write_failed") from None
        return replace(result, path=self._archive)

    # -- using ------------------------------------------------------------

    def outcome(self) -> PreviewResult | PackageResult | BatchReport:
        if not self.finished and not self.closed:
            raise BatchError("worker.still_running")
        if self.error is not None:
            raise self.error
        if self._result is None:
            raise BatchError("worker.closed")
        return self._result

    def save(self, destination: Path) -> BatchReport:
        """Synchronously publish through a separate worker for API compatibility."""
        preview = self.outcome()
        if not isinstance(preview, PreviewResult):
            raise BatchError("save.not_ready")
        with BatchJob.start_save(preview, destination) as job:
            result = job.result()
            if not isinstance(result, BatchReport):
                raise BatchError("worker.bad_result")
            return result

    def release(self) -> None:
        """Remove everything private."""
        self.closed = True
        self.request = b""
        self._result = None
        self._package_preview = None
        self._save_report = None
        self._final = None
        self._lines = protocol.Lines(protocol.MAX_STATUS_LINE)
        self._progress.clear()
        self.job.release()  # also removes the partial archive, journaled in it


class BatchJob:
    """A :class:`Session` driven with ``subprocess``. Use it from one thread."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._timers: list[threading.Timer] = []
        self._sent = threading.Event()
        _open_jobs.add(self)
        try:
            # Our own interpreter and module name: nothing here comes from a file.
            self._process = subprocess.Popen(  # nosec B603  # nosemgrep  # pylint: disable=consider-using-with
                _worker_command(),
                cwd=session.job.path.parent,
                env=session.environment(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            session.release()
            _open_jobs.discard(self)
            raise BatchError("worker.start_failed") from None
        # Both pipes are served here, so the caller never blocks on the worker.
        self._pump = threading.Thread(target=self._serve, daemon=True)
        self._pump.start()

    @classmethod
    def start_preview(cls, paths: Iterable[Path], options: BatchOptions) -> BatchJob:
        return cls(Session.preview(paths, options))

    @classmethod
    def start_package(
        cls,
        preview: PreviewResult,
        selections: Sequence[Selection],
        destination_zip: Path,
        *,
        descriptors: dict | None = None,
    ) -> BatchJob:
        return cls(Session.package(preview, selections, destination_zip, descriptors=descriptors))

    @classmethod
    def start_save(cls, preview: PreviewResult, destination: Path) -> BatchJob:
        return cls(Session.start_save(preview, destination))

    def _write(self, data: bytes) -> None:
        assert self._process.stdin is not None  # nosec B101
        with contextlib.suppress(OSError, ValueError):  # the worker may be gone
            view = memoryview(data)
            while view:
                view = view[os.write(self._process.stdin.fileno(), view) :]

    def _serve(self) -> None:
        self._write(self._session.request)
        self._sent.set()
        assert self._process.stdout is not None  # nosec B101
        with contextlib.suppress(OSError, ValueError):
            while data := os.read(self._process.stdout.fileno(), 1 << 16):
                self._session.feed(data)
                if self._session.broken:
                    self._process.kill()

    def poll(self) -> list[Progress]:
        return [] if self._session.closed else self._session.poll()

    def done(self) -> bool:
        if not self._session.finished and self._process.poll() is not None and not self._pump.is_alive():
            self._finish()
        return self._session.finished

    def result(self, timeout: float | None = None) -> PreviewResult | PackageResult | BatchReport:
        """What the job produced. It waits, so a GUI calls this after :meth:`done`."""
        if not self._session.finished and not self._session.closed:
            try:
                self._process.wait(timeout)
            except subprocess.TimeoutExpired:
                raise BatchError("worker.still_running") from None
            self._finish()
        return self._session.outcome()

    def _finish(self) -> None:
        self._process.wait()
        self._pump.join()
        self._stop_timers()
        for pipe in (self._process.stdin, self._process.stdout):
            if pipe is not None:
                pipe.close()
        self._session.finish(self._process.returncode, crashed=self._process.returncode < 0)

    def cancel(self) -> None:
        """Ask the worker to stop, then terminate, then kill it. Never blocks."""
        if self._session.finished or self._session.cancelled:
            return
        self._session.cancelled = True
        if self._sent.is_set():
            self._write(self._session.cancel_message())
        for delay, stop in ((1, self._process.terminate), (2, self._process.kill)):
            timer = threading.Timer(delay * CANCEL_GRACE_SECONDS, stop)
            timer.daemon = True
            timer.start()
            self._timers.append(timer)

    def save(self, destination: Path) -> BatchReport:
        return self._session.save(destination)

    def close(self) -> None:
        """Kill the worker if it still runs and remove everything private."""
        if self._session.closed:
            return
        if not self._session.finished:
            # No grace period: nothing of the job is kept, and a GUI waits here.
            self._session.cancelled = True
            self._process.kill()
            self._finish()
        self._stop_timers()
        try:
            self._session.release()
        finally:
            _open_jobs.discard(self)

    def _stop_timers(self) -> None:
        for timer in self._timers:
            timer.cancel()
        self._timers.clear()

    def __enter__(self) -> BatchJob:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


@atexit.register
def close_all() -> None:
    """Remove the private files of every job still open when the application exits."""
    for job in list(_open_jobs):
        try:
            job.close()
        except BatchError:
            import warnings

            warnings.warn("A private batch could not be closed safely.", RuntimeWarning, stacklevel=2)
