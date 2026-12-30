"""The desktop adapter of a batch job: one asynchronous ``QProcess`` (#1626).

Everything but driving the process is :class:`~fpdb_3_legacy.hh_batch.client.Session`.
Nothing here blocks the event loop: progress and the end of the job arrive as
signals, and :meth:`QtBatchJob.save` touches no Qt object, so it may run in a
thread.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace
from pathlib import Path
from threading import Thread
from time import monotonic

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from fpdb_3_legacy.hh_batch import client, provisional, staging
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    BatchReport,
    PackageResult,
    PreviewResult,
    Progress,
    Selection,
)

# How long close() waits for a killed worker.
_KILL_WAIT_MS = 5000


class QtBatchJob(QObject):
    """One preview or one package build, driven from the thread that owns it."""

    progressed = Signal()  # read poll()
    finished = Signal()  # read result()
    failed = Signal(str)  # the reason code; result() raises it with its counts
    _settled = Signal()

    def __init__(self, session: client.Session, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._closing = False
        self._announced = False
        self._finisher: Thread | None = None
        self._settled.connect(self._announce)
        self._process = QProcess(self)
        environment = QProcessEnvironment()
        for name, value in session.environment().items():
            environment.insert(name, value)
        self._process.setProcessEnvironment(environment)
        self._process.setWorkingDirectory(str(session.job.path.parent))
        self._process.setStandardErrorFile(QProcess.nullDevice())
        self._process.readyReadStandardOutput.connect(self._read)
        self._process.finished.connect(self._ended)
        self._process.errorOccurred.connect(self._error)
        self._escalation = QTimer(self)
        self._escalation.timeout.connect(self._escalate)
        self._terminated = False
        client._open_jobs.add(self)
        program, *arguments = client._worker_command()
        self._process.start(program, arguments)
        self._process.write(session.request)

    @classmethod
    def start_preview(
        cls, paths: Iterable[Path], options: BatchOptions, *, parent: QObject | None = None,
        reuse: provisional.Reuse | None = None,
    ) -> QtBatchJob:
        return cls(client.Session.preview(paths, replace(options, review_alignment=True), reuse=reuse), parent)

    @classmethod
    def start_package(
        cls,
        preview: PreviewResult,
        selections: Sequence[Selection],
        destination_zip: Path,
        *,
        descriptors: dict | None = None,
        parent: QObject | None = None,
    ) -> QtBatchJob:
        return cls(client.Session.package(preview, selections, destination_zip, descriptors=descriptors), parent)

    @classmethod
    def start_save(cls, preview: PreviewResult, destination: Path, *, parent: QObject | None = None) -> QtBatchJob:
        """Publish asynchronously. Keep the preview job open until this job finishes."""
        return cls(client.Session.start_save(preview, destination), parent)

    def _read(self) -> None:
        self._session.feed(bytes(self._process.readAllStandardOutput().data()))
        if self._session.broken:
            self._process.kill()
        elif not self._closing:
            self.progressed.emit()

    def _ended(self, exit_code: int, status: QProcess.ExitStatus) -> None:
        self._read()
        if self._finisher is not None:
            return

        def finish() -> None:
            # Result collection and cleanup may touch a slow filesystem.
            try:
                self._session.finish(exit_code, crashed=status == QProcess.ExitStatus.CrashExit)
            except BaseException:
                # Never expose exception text from result collection or leave
                # the desktop waiting for a signal that will never arrive.
                self._session.error = BatchError("worker.bad_result")
                if self._session._save_report is not None and staging.publication_committed(self._session.job.stage):
                    self._session.error = BatchError("save.commit_uncertain")
                try:
                    self._session._release_job()
                except BaseException:
                    self._session.error = BatchError("worker.cleanup_failed")
                self._session.finished = True
            finally:
                try:
                    self._settled.emit()
                except RuntimeError:
                    pass  # The Qt owner was destroyed after closing.

        self._finisher = Thread(target=finish, daemon=True)
        self._finisher.start()

    def _error(self, error: QProcess.ProcessError) -> None:
        # The only error without a finished() signal.
        if error == QProcess.ProcessError.FailedToStart:
            self._session.fail("worker.start_failed")
            self._announce()

    def _announce(self) -> None:
        self._escalation.stop()
        if self._closing:
            return
        self._announced = True
        if self._session.error is None:
            self.finished.emit()
        else:
            self.failed.emit(self._session.error.code)

    def provisional_directory(self) -> Path:
        """Private directory owned by this job, valid until the job is closed."""
        return self._session.job.stage / "provisional"

    def poll(self) -> list[Progress]:
        return [] if self._session.closed else self._session.poll()

    def done(self) -> bool:
        return self._announced or (self._closing and self._session.finished)

    def result(self, timeout: float | None = None) -> PreviewResult | PackageResult | BatchReport:
        """What the job produced; waits only when given a ``timeout``."""
        if timeout is not None and not self._session.finished and not self._session.closed:
            deadline = monotonic() + timeout
            self._process.waitForFinished(int(timeout * 1000))
            if self._finisher is not None:
                self._finisher.join(max(0, deadline - monotonic()))
        return self._session.outcome()

    def cancel(self) -> None:
        """Ask the worker to stop, then terminate, then kill it. Never blocks."""
        # Once the process has exited, only result collection remains.
        if self._finisher is not None or self._session.finished or self._session.cancelled:
            return
        self._session.cancelled = True
        self._process.write(self._session.cancel_message())
        self._escalation.start(int(client.CANCEL_GRACE_SECONDS * 1000))

    def _escalate(self) -> None:
        if self._terminated:
            self._process.kill()
        else:
            self._terminated = True
            self._process.terminate()

    def save(self, destination: Path) -> BatchReport:
        """Synchronous compatibility API. Desktop callers should use start_save()."""
        return self._session.save(destination)

    def discard(self) -> None:
        """Close a disposable job and forget its private request and result."""
        self.close()

    def close(self) -> None:
        """Kill the worker if it still runs and remove everything private."""
        if self._session.closed:
            return
        self._closing = True
        if not self._session.finished:
            self._session.cancelled = True
            try:
                self._process.kill()
                self._process.waitForFinished(_KILL_WAIT_MS)
                if self._process.state() != QProcess.ProcessState.NotRunning:
                    raise BatchError("worker.stop_failed")
            except RuntimeError:
                # A destroyed QProcess cannot prove that the worker has exited.
                raise BatchError("worker.stop_failed") from None
            if self._finisher is None:
                self._session.finish(-1, crashed=True)
        # The session may mark itself finished before the finalizer returns.
        # Do not release its resources until that thread has actually stopped.
        if self._finisher is not None:
            self._finisher.join(_KILL_WAIT_MS / 1000)
            if self._finisher.is_alive():
                raise BatchError("worker.cleanup_failed")
        try:
            self._session.release()
        finally:
            client._open_jobs.discard(self)
