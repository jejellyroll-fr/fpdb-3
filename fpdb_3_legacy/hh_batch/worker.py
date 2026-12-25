"""The process that parses and rewrites hand histories for one job (#1626).

Run as ``python -m fpdb_3_legacy.hh_batch.worker <job directory>`` (or through
``--run-module`` in a frozen build). ``anonymize_hh`` replaces ``Hand.addPlayer``
and converters write raw hand extracts, names and paths to their logs: both
stay in this process. Logging and the standard streams are cut before any
converter is imported, and the only things that cross back are the files of the
private job directory: progress counts, then a result or a reason code.

Importing this module imports no converter; the GUI uses its serialisation.
"""

from __future__ import annotations

import json
import logging
import os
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

from fpdb_3_legacy.hh_batch import staging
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
    Profile,
    Progress,
    Selection,
    Severity,
    SourceItem,
)

MODULE = "fpdb_3_legacy.hh_batch.worker"
REQUEST = "request.json"
RESULT = "result.json"
PROGRESS = "progress.jsonl"
CANCEL = "cancel"

_PROGRESS_INTERVAL = 0.05
_WATCH_INTERVAL = 0.5


# -- serialisation: plain JSON, nothing is ever unpickled from disk -----------


def options_to_json(options: BatchOptions) -> dict[str, Any]:
    return {
        "profile": options.profile.value,
        "hero": options.hero,
        "mapping_path": None if options.mapping_path is None else str(Path(options.mapping_path).absolute()),
        "time_shift": None if options.time_shift is None else options.time_shift.total_seconds(),
        "room": options.room,
    }


def options_from_json(data: Mapping[str, Any]) -> BatchOptions:
    shift, mapping = data["time_shift"], data["mapping_path"]
    return BatchOptions(
        profile=Profile(data["profile"]),
        hero=data["hero"],
        mapping_path=None if mapping is None else Path(mapping),
        time_shift=None if shift is None else timedelta(seconds=shift),
        room=data["room"],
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
    }


def package_from_json(data: Mapping[str, Any]) -> PackageResult:
    return PackageResult(
        path=Path(data["path"]),
        entries=tuple(data["entries"]),
        findings=_findings(data["findings"]),
        offer_text=data["offer_text"],
    )


# -- the worker process -------------------------------------------------------


def _silence() -> None:
    """Nothing a converter says may leave this process."""
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    # Kept open for the life of the process. A windowed build has no streams.
    devnull = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    for descriptor in (1, 2):
        try:
            os.dup2(devnull.fileno(), descriptor)
        except OSError:
            continue
    sys.stdout = sys.stderr = devnull


def _reporter(path: Path) -> Callable[[Progress], None]:
    last_stage, last_time = "", 0.0

    def report(progress: Progress) -> None:
        nonlocal last_stage, last_time
        now = time.monotonic()
        if progress.stage == last_stage and progress.done < progress.total and now - last_time < _PROGRESS_INTERVAL:
            return
        last_stage, last_time = progress.stage, now
        with path.open("a", encoding="ascii") as handle:
            handle.write(json.dumps(asdict(progress)) + "\n")

    return report


def _watch_owner(job_dir: Path) -> None:
    """Leave, and take the private files along, when the process that asked is gone."""
    if not staging.lock_path(job_dir).exists():
        return

    def watch() -> None:
        while not staging.abandoned(job_dir):
            time.sleep(_WATCH_INTERVAL)
        staging.discard(job_dir)
        os._exit(3)

    threading.Thread(target=watch, daemon=True).start()


def _run(job_dir: Path, request: Mapping[str, Any]) -> dict[str, Any]:
    progress = _reporter(job_dir / PROGRESS)
    cancelled = (job_dir / CANCEL).exists
    # The imports stay literal so that PyInstaller collects both modules.
    if request["kind"] == "preview":
        from fpdb_3_legacy.hh_batch import engine

        preview = engine.build_preview(
            [Path(path) for path in request["paths"]],
            options_from_json(request["options"]),
            job_dir / "stage",
            progress=progress,
            should_cancel=cancelled,
        )
        return preview_to_json(preview)

    preview = preview_from_json(request["preview"], Path(request["staging_dir"]))
    staging.check_sources(preview)
    staging.read_validated_outputs(preview)
    from fpdb_3_legacy.hh_batch import package

    result = package.build_package(
        preview,
        [_selection_from_json(entry) for entry in request["selections"]],
        Path(request["archive"]),
        descriptors=request["descriptors"],
        progress=progress,
        should_cancel=cancelled,
    )
    return package_to_json(result)


def _failure(code: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {"ok": False, "code": code, "params": dict(params or {})}


def main(argv: list[str] | None = None) -> int:
    _silence()
    argv = sys.argv[1:] if argv is None else argv
    job_dir = Path(argv[0])
    # Never the user's configuration folder, and no temporary file elsewhere.
    os.environ["FPDB_DATA_DIR"] = str(job_dir / "data")
    os.environ["FPDB_HUD_NOTIFY"] = "0"
    tempfile.tempdir = str(job_dir / "tmp")
    try:
        request = json.loads((job_dir / REQUEST).read_bytes())
        (job_dir / REQUEST).unlink()
        _watch_owner(job_dir)
        payload = {"ok": True, "result": _run(job_dir, request)}
    except BatchError as error:
        payload = _failure(error.code, error.params)
    except MemoryError:
        payload = _failure("worker.out_of_memory")
    except OSError:
        payload = _failure("worker.io_error")
    # Everything else, SystemExit included: its message may name a file or a
    # player, so only the type of the error is reported.
    except BaseException as error:  # noqa: BLE001
        payload = _failure("worker.internal", {"error": type(error).__name__})
    temporary = job_dir / f"{RESULT}.tmp"
    staging.write_private(temporary, json.dumps(payload).encode("ascii"))
    os.replace(temporary, job_dir / RESULT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
