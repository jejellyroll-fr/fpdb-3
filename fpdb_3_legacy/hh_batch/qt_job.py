"""The desktop adapter of a batch job: one asynchronous ``QProcess`` (#1626).

Everything but driving the process is :class:`~fpdb_3_legacy.hh_batch.client.Session`.
Nothing here blocks the event loop: progress and the end of the job arrive as
signals, and :meth:`QtBatchJob.save` touches no Qt object, so it may run in a
thread.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Sequence
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from fpdb_3_legacy.hh_batch import client
from fpdb_3_legacy.hh_batch.contracts import (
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

    def __init__(self, session: client.Session, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._closing = False
        self._process = QProcess(self)
        environment = QProcessEnvironment()
        for name, value in session.environment().items():
            environment.insert(name, value)
        self._process.setProcessEnvironment(environment)
        self._process.setWorkingDirectory(str(session.job.path))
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
        cls, paths: Iterable[Path], options: BatchOptions, *, parent: QObject | None = None
    ) -> QtBatchJob:
        return cls(client.Session.preview(paths, options), parent)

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

    def _read(self) -> None:
        self._session.feed(bytes(self._process.readAllStandardOutput().data()))
        if self._session.broken:
            self._process.kill()
        elif not self._closing:
            self.progressed.emit()

    def _ended(self, exit_code: int, status: QProcess.ExitStatus) -> None:
        self._read()
        self._session.finish(exit_code, crashed=status == QProcess.ExitStatus.CrashExit)
        self._announce()

    def _error(self, error: QProcess.ProcessError) -> None:
        # The only error without a finished() signal.
        if error == QProcess.ProcessError.FailedToStart:
            self._session.fail("worker.start_failed")
            self._announce()

    def _announce(self) -> None:
        self._escalation.stop()
        if self._closing:
            return
        if self._session.error is None:
            self.finished.emit()
        else:
            self.failed.emit(self._session.error.code)

    def poll(self) -> list[Progress]:
        return [] if self._session.closed else self._session.poll()

    def done(self) -> bool:
        return self._session.finished

    def result(self, timeout: float | None = None) -> PreviewResult | PackageResult:
        """What the job produced; waits only when given a ``timeout``."""
        if timeout is not None and not self._session.finished and not self._session.closed:
            self._process.waitForFinished(int(timeout * 1000))
        return self._session.outcome()

    def cancel(self) -> None:
        """Ask the worker to stop, then terminate, then kill it. Never blocks."""
        if self._session.finished or self._session.cancelled:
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
        return self._session.save(destination)

    def close(self) -> None:
        """Kill the worker if it still runs and remove everything private."""
        if self._session.closed:
            return
        self._closing = True
        if not self._session.finished:
            self._session.cancelled = True
            # At exit Qt may already have destroyed the process object.
            with contextlib.suppress(RuntimeError):
                self._process.kill()
                self._process.waitForFinished(_KILL_WAIT_MS)
            self._session.finish(-1, crashed=True)
        self._session.release()
        client._open_jobs.discard(self)
