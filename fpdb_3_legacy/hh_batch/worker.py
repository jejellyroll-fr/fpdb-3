"""The process that parses and rewrites hand histories for one job (#1626).

Run as ``python -m fpdb_3_legacy.hh_batch.worker`` (or through ``--run-module``
in a frozen build), with nothing on the command line: the request arrives on
stdin (:mod:`protocol`). Converters write raw hand extracts, names and paths to
their logs and share process-wide state such as the error handler: all of it
stays in this process (#1625). The original stdout is kept for the protocol;
logging, stdout and stderr are cut before any converter is imported. Private
results go through a file of the private job directory.

Importing this module imports no converter; the GUI uses its serialisation.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import logging
import os
import select
import subprocess  # nosec B404  # subprocesses use the fixed worker dispatcher
import sys
import tempfile
import threading
import time
import warnings
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from typing import Any

from fpdb_3_legacy.hh_batch import protocol, provisional, staging
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    BatchReport,
    FileResult,
    FileState,
    Finding,
    HandEntry,
    InputStatus,
    PackageResult,
    PreviewResult,
    PreviewSpan,
    Profile,
    Progress,
    Selection,
    Severity,
    SourceItem,
)
from fpdb_3_legacy.hh_batch.policies import Category
from fpdb_3_legacy.subprocess_launch import python_module_command

MODULE = "fpdb_3_legacy.hh_batch.worker"
RESULT = "result.json"

_PROGRESS_INTERVAL = 0.05
_WATCH_INTERVAL = 0.5
_ORPHAN_WAIT = 5.0
_PUBLICATION_LOCK = threading.RLock()


# -- serialisation: plain JSON, nothing is ever unpickled from disk -----------


def options_to_json(options: BatchOptions) -> dict[str, Any]:
    return {
        "profile": options.profile.value,
        "hero": options.hero,
        "mapping_path": None if options.mapping_path is None else str(Path(options.mapping_path).absolute()),
        "time_shift": None if options.time_shift is None else options.time_shift.total_seconds(),
        "room": options.room,
        "review_alignment": options.review_alignment,
    }


def options_from_json(data: Mapping[str, Any]) -> BatchOptions:
    if set(data) != {"profile", "hero", "mapping_path", "time_shift", "room", "review_alignment"}:
        raise BatchError("privacy.unsupported_options")
    if not isinstance(data["review_alignment"], bool):
        raise BatchError("privacy.unsupported_options")
    shift, mapping = data["time_shift"], data["mapping_path"]
    return BatchOptions(
        profile=Profile(data["profile"]),
        hero=data["hero"],
        mapping_path=None if mapping is None else Path(mapping),
        time_shift=None if shift is None else timedelta(seconds=shift),
        room=data["room"],
        review_alignment=data["review_alignment"],
    )


def _finding_to_json(finding: Finding) -> dict[str, Any]:
    return {
        "code": finding.code,
        "severity": finding.severity.value,
        "file_ordinal": finding.file_ordinal,
        "hand_ordinal": finding.hand_ordinal,
        "params": dict(finding.params),
    }


def _findings(data: list[dict[str, Any]]) -> tuple[Finding, ...]:
    return tuple(Finding(**{**entry, "severity": Severity(entry["severity"])}) for entry in data)


def _report_to_json(report: BatchReport) -> dict[str, Any]:
    return {
        "profile": report.profile.value,
        "files": [
            {
                "ordinal": result.ordinal,
                "state": result.state.value,
                "output_name": result.output_name,
                "hands": result.hands,
                "findings": [_finding_to_json(finding) for finding in result.findings],
                "room": result.room,
                "kind": result.kind,
                "games": list(result.games),
            }
            for result in report.files
        ],
        "findings": [_finding_to_json(finding) for finding in report.findings],
        "masked": dict(report.masked),
        "retained": list(report.retained),
        "cancelled": report.cancelled,
    }


def _file_result(data: Mapping[str, Any]) -> FileResult:
    # An output name is later joined to a folder: never let it name another one.
    if data["output_name"] and not staging.safe_output_name(data["output_name"]):
        raise BatchError("save.unsafe_name", file_ordinal=data["ordinal"])
    return FileResult(
        **{
            **data,
            "state": FileState(data["state"]),
            "findings": _findings(data["findings"]),
            "games": tuple(data["games"]),
        }
    )


def _report_from_json(data: Mapping[str, Any]) -> BatchReport:
    return BatchReport(
        profile=Profile(data["profile"]),
        files=tuple(_file_result(entry) for entry in data["files"]),
        findings=_findings(data["findings"]),
        masked=data["masked"],
        retained=tuple(data["retained"]),
        cancelled=data["cancelled"],
    )


def preview_to_json(preview: PreviewResult) -> dict[str, Any]:
    return {
        "report": _report_to_json(preview.report),
        "items": [{**asdict(item), "path": str(item.path), "status": item.status.value} for item in preview.items],
        "mapping": {kind: dict(table) for kind, table in preview.mapping.items()},
        "options": options_to_json(preview.options),
        "hero": preview.hero,
        "time_shift": preview.time_shift.total_seconds(),
        "output_sha256": {str(ordinal): digest for ordinal, digest in preview.output_sha256.items()},
        "hands": [asdict(hand) for hand in preview.hands],
        "spans": {str(ordinal): [asdict(span) for span in spans] for ordinal, spans in preview.spans.items()},
        "removed_lines": {str(ordinal): list(rows) for ordinal, rows in preview.removed_lines.items()},
    }


def preview_from_json(data: Mapping[str, Any], staging_dir: Path) -> PreviewResult:
    """``staging_dir`` is the job's own: the data never chooses where to read."""
    return PreviewResult(
        report=_report_from_json(data["report"]),
        items=tuple(
            SourceItem(**{**item, "path": Path(item["path"]), "status": InputStatus(item["status"])})
            for item in data["items"]
        ),
        staging_dir=staging_dir,
        mapping=data["mapping"],
        options=options_from_json(data["options"]),
        hero=data["hero"],
        time_shift=timedelta(seconds=data["time_shift"]),
        output_sha256={int(ordinal): digest for ordinal, digest in data["output_sha256"].items()},
        hands=tuple(HandEntry(**hand) for hand in data["hands"]),
        spans={int(ordinal): tuple(PreviewSpan(Category(span["category"]), span["start"], span["end"]) for span in spans)
               for ordinal, spans in data.get("spans", {}).items()},
        removed_lines={int(ordinal): tuple((Category(category), count) for category, count in rows)
                       for ordinal, rows in data.get("removed_lines", {}).items()},
    )


def selection_to_json(selection: Selection) -> dict[str, Any]:
    return asdict(selection)


def _selection_from_json(data: Mapping[str, Any]) -> Selection:
    ordinals = data["hand_ordinals"]
    return Selection(data["file_ordinal"], None if ordinals is None else tuple(ordinals), data["code"])


def package_to_json(result: PackageResult) -> dict[str, Any]:
    return {
        "path": str(result.path),
        "entries": list(result.entries),
        "findings": [_finding_to_json(finding) for finding in result.findings],
        "offer_text": result.offer_text,
        "archive_sha256": result.archive_sha256,
    }


def package_from_json(data: Mapping[str, Any]) -> PackageResult:
    return PackageResult(
        path=Path(data["path"]),
        entries=tuple(data["entries"]),
        findings=_findings(data["findings"]),
        offer_text=data["offer_text"],
        archive_sha256=data["archive_sha256"],
    )


# -- the worker process -------------------------------------------------------


def _silence() -> None:
    """Nothing a converter says may leave this process."""
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    # Kept open for the life of the process. A windowed build has no streams.
    devnull = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115  # pylint: disable=consider-using-with
    for descriptor in (1, 2):
        try:
            os.dup2(devnull.fileno(), descriptor)
        except OSError:
            continue
    sys.stdout = sys.stderr = devnull


def _send(channel: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(channel, view) :]


class _Inbox:
    """The lines the application writes to stdin, read without a thread.

    A thread blocked on stdin can hang imports on Windows, so the worker looks
    only when asked, and only when something is there.
    """

    def __init__(self) -> None:
        self._lines = protocol.Lines()
        self._ready: list[bytes] = []
        self._open = True

    def _read(self) -> None:
        try:
            data = os.read(0, 1 << 16)
        except OSError:
            data = b""
        self._open = bool(data)
        self._ready += self._lines.feed(data)

    def _readable(self) -> bool:
        try:
            if sys.platform == "win32":
                import _winapi
                import msvcrt

                return _winapi.PeekNamedPipe(msvcrt.get_osfhandle(0))[0] > 0
            return bool(select.select([0], [], [], 0)[0])
        except OSError:
            self._open = False
            return False

    def first(self) -> bytes:
        while not self._ready and self._open:
            self._read()
        return self._ready.pop(0)

    def pending(self) -> list[bytes]:
        while self._open and self._readable():
            self._read()
        lines, self._ready = self._ready, []
        return lines


def _cancellation(inbox: _Inbox, job: str, owner_abandoned: threading.Event | None = None) -> Callable[[], bool]:
    cancelled = False

    def should_cancel() -> bool:
        nonlocal cancelled
        if owner_abandoned is not None and owner_abandoned.is_set():
            return True
        for line in inbox.pending():
            try:
                cancelled |= protocol.decode(line, job)["type"] == "cancel"
            except protocol.ProtocolError:
                continue
        return cancelled

    return should_cancel


def _reporter(channel: int, job: str) -> Callable[[Progress], None]:
    last_stage, last_time = "", 0.0

    def report(progress: Progress) -> None:
        nonlocal last_stage, last_time
        now = time.monotonic()
        if (progress.stage != "preview" and progress.stage == last_stage
                and progress.done < progress.total and now - last_time < _PROGRESS_INTERVAL):
            return
        last_stage, last_time = progress.stage, now
        ordinal = progress.file_ordinal
        _send(
            channel,
            protocol.encode(
                job,
                "progress",
                phase=protocol.safe_phase(progress.stage),
                done=int(progress.done),
                total=int(progress.total),
                file_ordinal=None if ordinal is None else int(ordinal),
            ),
        )

    return report


def _watch_owner(job_dir: Path, owner_abandoned: threading.Event | None = None) -> None:
    """Leave, and take the private files along, when the process that asked is gone."""
    if not staging.lock_path(job_dir).exists():
        return

    def watch() -> None:
        while not staging.abandoned(job_dir):
            time.sleep(_WATCH_INTERVAL)
        if owner_abandoned is not None:
            owner_abandoned.set()
        if sys.platform == "win32":
            try:
                _schedule_reaper(job_dir)
            except Exception:
                # A failed reaper launch leaves the journal for a later sweep.
                return
            finally:
                os._exit(3)
            return  # pylint: disable=unreachable  # exercised with a replaced _exit
        # Never recover a transaction while this worker is still publishing.
        # If it cannot stop promptly, leave its journal for the next sweep.
        if _PUBLICATION_LOCK.acquire(timeout=_ORPHAN_WAIT):  # pylint: disable=consider-using-with  # timed acquisition
            try:
                _leave(job_dir)
            finally:
                os._exit(3)
                _PUBLICATION_LOCK.release()  # pylint: disable=unreachable  # exercised with a replaced _exit
            return
        # A non-cooperative parser may still be writing. Reap only after this
        # process has exited, when no writer can recreate private files.
        try:
            _schedule_posix_reaper(job_dir)
        finally:
            os._exit(3)

    threading.Thread(target=watch, daemon=True).start()


def _leave(job_dir: Path) -> None:
    """Best effort cleanup; a failed removal retains the journal for a sweep."""
    try:
        os.chdir(job_dir.parent)
    except OSError:
        return
    try:
        staging.discard(job_dir)
    except BatchError:
        pass


def _schedule_reaper(job_dir: Path) -> None:
    """On Windows, inherit a handle to this worker and reap after it has exited."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x00100000, True, os.getpid())  # SYNCHRONIZE
    if not handle:
        return
    try:
        startup = subprocess.STARTUPINFO()  # nosemgrep  # Windows handle inheritance, fixed dispatcher
        startup.lpAttributeList = {"handle_list": [handle]}
        child = subprocess.Popen(  # nosec B603  # nosemgrep  # pylint: disable=consider-using-with
            python_module_command(MODULE, "--reap"),
            cwd=job_dir.parent,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=startup,
            creationflags=subprocess.CREATE_NO_WINDOW,
            close_fds=True,
        )
        if child.stdin is not None:
            with child.stdin as stream:
                stream.write(json.dumps({"job": str(job_dir), "handle": int(handle)}).encode("ascii"))
    except OSError:
        # The next startup can retry cleanup from the retained journal.
        pass
    finally:
        kernel.CloseHandle(handle)


def _schedule_posix_reaper(job_dir: Path) -> None:
    """Arrange cleanup after process exit using an inherited pipe for lifetime."""
    read_end, write_end = os.pipe()
    try:
        # The reaper must outlive this process and wait for the pipe to close.
        child = subprocess.Popen(  # nosec B603  # nosemgrep  # pylint: disable=consider-using-with
            python_module_command(MODULE, "--reap-fd", str(read_end)),
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            pass_fds=(read_end,), cwd=job_dir.parent,
        )
        if child.stdin is not None:
            with child.stdin as stream:
                stream.write(json.dumps({"job": str(job_dir)}).encode("ascii"))
    except OSError:
        os.close(write_end)  # A later sweep can still recover the journal.
    finally:
        os.close(read_end)
    # Keep write_end open until os._exit closes it.


def _reap_after_exit(fd: int) -> int:
    try:
        with os.fdopen(os.dup(0), "rb") as stream:
            data = json.loads(stream.read(65536))
        job_dir = Path(data["job"])
        if not job_dir.is_absolute() or staging._job_root(job_dir / "stage") is None:
            return 1
        while os.read(fd, 1):
            pass
        os.close(fd)
        return 0 if staging.discard(job_dir) else 1
    except (OSError, ValueError, TypeError, KeyError, BatchError):
        return 1


def _reap() -> int:
    """Wait for the inherited worker handle before attempting any deletion."""
    if sys.platform != "win32":
        return 1
    import ctypes
    from ctypes import wintypes

    try:
        with os.fdopen(os.dup(0), "rb") as stream:
            data = json.loads(stream.read(65536))
        job_dir, handle = Path(data["job"]), int(data["handle"])
        valid_name = len(job_dir.name) == 20 and job_dir.name.startswith("job-")
        valid_name = valid_name and all(char in "0123456789abcdef" for char in job_dir.name[4:])
        if not job_dir.is_absolute() or job_dir.parent.name != "fpdb-hh-anon" or not valid_name:
            return 1
        if not staging.lock_path(job_dir).exists():
            return 1
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        try:
            if kernel.WaitForSingleObject(handle, 15000) != 0:
                return 1
        finally:
            kernel.CloseHandle(handle)
        for _attempt in range(30):
            try:
                if staging.discard(job_dir):
                    return 0
            except BatchError:
                pass
            time.sleep(0.1)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return 1


def _deliver(channel: int, message: bytes, job_dir: Path) -> None:
    """Handle a broken pipe that precedes the owner lock being released."""
    try:
        _send(channel, message)
    except OSError:
        deadline = time.monotonic() + _ORPHAN_WAIT
        while staging.lock_path(job_dir).exists():
            if staging.abandoned(job_dir):
                if sys.platform == "win32":
                    _schedule_reaper(job_dir)
                else:
                    with _PUBLICATION_LOCK:
                        _leave(job_dir)
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        raise


def _run(
    job_dir: Path,
    request: Mapping[str, Any],
    progress: Callable[[Progress], None],
    cancelled: Callable[[], bool],
) -> dict[str, Any]:
    # The stages are loaded here, after the private data folder is set. PyInstaller
    # collects them through the launcher's hook.
    if request["kind"] == "preview":
        from fpdb_3_legacy.hh_batch import engine

        reuse = {"reuse": provisional.from_json(request["reuse"])} if request.get("reuse") is not None else {}
        preview = engine.build_preview(
            [Path(path) for path in request["paths"]],
            options_from_json(request["options"]),
            job_dir / "stage",
            progress=progress,
            should_cancel=cancelled,
            **reuse,
        )
        return preview_to_json(preview)

    preview = preview_from_json(request["preview"], Path(request["staging_dir"]))
    if request["kind"] == "save":
        progress(Progress("save", 0, 1))
        with _PUBLICATION_LOCK:
            staging.commit(
                preview, Path(request["destination"]), should_cancel=cancelled, transaction_dir=job_dir / "stage"
            )
        return {"saved": True}
    staging.check_sources(preview)
    staging.read_validated_outputs(preview)
    package = importlib.import_module("fpdb_3_legacy.hh_batch.package")
    result = package.build_package(
        preview,
        [_selection_from_json(entry) for entry in request["selections"]],
        Path(request["archive"]),
        descriptors=request["descriptors"],
        progress=progress,
        should_cancel=cancelled,
    )
    return package_to_json(result)


def _outcome(
    job: str, request: Mapping[str, Any], channel: int, inbox: _Inbox, owner_abandoned: threading.Event | None = None
) -> bytes:
    """The final message: the result file's digest, or a reason code."""
    code, params = "worker.internal", {}
    try:
        job_dir = Path(request["job_dir"])
        # Never the user's configuration folder, and no temporary file elsewhere.
        os.environ["FPDB_DATA_DIR"] = str(job_dir / "data")
        tempfile.tempdir = str(job_dir / "tmp")
        _watch_owner(job_dir, owner_abandoned)
        produced = _run(job_dir, request, _reporter(channel, job), _cancellation(inbox, job, owner_abandoned))
        data = json.dumps(produced).encode("ascii")
        temporary = job_dir / f"{RESULT}.tmp"
        staging.write_private(temporary, data)
        os.replace(temporary, job_dir / RESULT)
        return protocol.encode(job, "completed", digest=hashlib.sha256(data).hexdigest())
    except BatchError as error:
        if protocol.is_code(error.code):
            code, params = error.code, protocol.safe_params(error.params)
    except MemoryError:
        code = "worker.out_of_memory"
    except OSError:
        code = "worker.io_error"
    # Everything else, SystemExit included: its message may name a file or a
    # player, so only the type of the error is reported.
    except BaseException as error:
        params = protocol.safe_params({"error": type(error).__name__})
    return protocol.encode(job, "failed", code=code, params=params)


def main() -> int:
    if sys.argv[1:] == ["--reap"]:
        return _reap()
    if len(sys.argv) == 3 and sys.argv[1] == "--reap-fd" and sys.platform != "win32":
        try:
            return _reap_after_exit(int(sys.argv[2]))
        except ValueError:
            return 1
    try:
        channel = os.dup(1)  # the protocol keeps the original stdout
        _silence()
        os.umask(0o077)  # whatever the engine creates is its owner's only
        os.environ["FPDB_HUD_NOTIFY"] = "0"
        inbox = _Inbox()
        request = json.loads(inbox.first())
        if request["v"] != protocol.VERSION or request["type"] != "request":
            return 1
        job = request["job"]
        # A watchdog may clean only after preview, result writing or publication
        # has stopped. Save also takes this reentrant lock inside _run.
        with _PUBLICATION_LOCK:
            message = _outcome(job, request, channel, inbox, threading.Event())
        _deliver(channel, message, Path(request["job_dir"]))
    # No traceback: a windowed build could show it. The application reports
    # the missing final message.
    except BaseException:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
