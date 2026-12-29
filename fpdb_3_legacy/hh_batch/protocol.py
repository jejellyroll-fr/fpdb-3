"""Versioned JSON Lines between the application and one batch worker (#1626).

The application writes one ``request`` to the worker's stdin, then possibly a
``cancel``. The worker answers on its original stdout with ``progress`` lines
and one final ``completed`` or ``failed``. Every message carries the version and
the job id. Status messages hold ordinals, counts, a phase and reason codes:
anything else is a protocol error, so no name or path can travel in them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

VERSION = 1
# A status line is tiny; only the request, going the other way, may be long.
MAX_STATUS_LINE = 1 << 16

_DIGEST = re.compile(r"[0-9a-f]{64}")
# Status crosses a privacy boundary. A syntactically valid identifier can still
# be a player name, so accept only values emitted by the batch implementation.
_PHASES = frozenset({"scan", "identity", "transform", "preview", "validate", "save", "package", "working"})
_CODES = frozenset(
    {
        "worker.internal",
        "worker.out_of_memory",
        "worker.io_error",
        "worker.engine_failed",
        "worker.staging_not_empty",
        "worker.staging_unavailable",
        "worker.cleanup_failed",
        "worker.stop_failed",
        "worker.cancelled",
        "worker.protocol",
        "worker.crashed",
        "worker.bad_result",
        "worker.start_failed",
        "worker.still_running",
        "worker.closed",
        "inventory.cancelled",
        "privacy.unknown_line",
        "privacy.unsupported_options",
        "privacy.unsupported_encoding",
        "save.not_ready",
        "save.staging_invalid",
        "save.mapping_unrelated",
        "save.mapping_conflict",
        "save.mapping_unsafe",
        "save.mapping_inside_input",
        "save.mapping_failed",
        "save.destination_exists",
        "save.destination_unsafe",
        "save.destination_unavailable",
        "save.destination_inside_input",
        "save.permission_denied",
        "save.source_changed",
        "save.unsafe_name",
        "save.name_collision",
        "save.staging_changed",
        "save.incomplete_batch",
        "save.write_failed",
        "save.cleanup_failed",
        "save.rollback_failed",
        "save.commit_uncertain",
        "package.unsafe_entry",
        "package.unreadable_output",
        "package.unknown_file",
        "package.file_not_validated",
        "package.format_unsupported",
        "package.output_changed",
        "package.hand_count_mismatch",
        "package.extraction_unsupported",
        "package.empty_selection",
        "package.unknown_hand",
        "package.window_not_consecutive",
        "package.window_across_tournaments",
        "package.window_without_game_change",
        "package.unrecognised_heading",
        "package.incomplete_hand",
        "package.invalid_code",
        "package.descriptor_rejected",
        "package.offer_needs_code",
        "package.destination_invalid",
        "package.destination_exists",
        "package.destination_in_repository",
        "package.destination_in_input",
        "package.reopen_failed",
        "package.reparse_failed",
        "package.source_mismatch",
        "package.profile_not_packageable",
        "package.batch_not_ready",
        "package.staged_output_missing",
        "package.source_changed",
        "package.private_value_found",
        "package.validator_unavailable",
        "package.revalidation_failed",
        "package.cancelled",
        "package.write_failed",
    }
)
_ERROR_TYPES = frozenset(
    {"ValueError", "TypeError", "OSError", "RuntimeError", "SystemExit", "KeyboardInterrupt", "Exception"}
)
_ORDINAL_CODES = frozenset(
    {
        "privacy.unknown_line",
        "privacy.unsupported_options",
        "save.source_changed",
        "save.unsafe_name",
        "save.name_collision",
        "save.staging_changed",
        "save.staging_invalid",
    }
)
_PACKAGE_FILE_CODES = frozenset(
    {
        "package.unsafe_entry",
        "package.unreadable_output",
        "package.unknown_file",
        "package.file_not_validated",
        "package.format_unsupported",
        "package.output_changed",
        "package.hand_count_mismatch",
        "package.extraction_unsupported",
        "package.empty_selection",
        "package.unknown_hand",
        "package.unrecognised_heading",
        "package.incomplete_hand",
        "package.staged_output_missing",
        "package.source_changed",
        "package.private_value_found",
        "package.reparse_failed",
    }
)
_PACKAGE_WINDOW_CODES = frozenset(
    {"package.window_not_consecutive", "package.window_across_tournaments", "package.window_without_game_change"}
)
_DESCRIPTOR_FIELDS = frozenset({"unknown", "room", "game", "format", "limit", "stakes", "year", "language"})
_FIELDS = {
    "progress": {"phase", "done", "total", "file_ordinal"},
    "completed": {"digest"},
    "failed": {"code", "params"},
    "cancel": set(),
}


class ProtocolError(Exception):
    """A message that does not belong to this protocol or this job."""


def encode(job: str, message_type: str, /, **fields: Any) -> bytes:
    return json.dumps({"v": VERSION, "job": job, "type": message_type, **fields}).encode("ascii") + b"\n"


def _is_int(value: Any) -> bool:
    """A number, not a flag: ``True`` is an ``int`` too."""
    return isinstance(value, int) and not isinstance(value, bool)


def safe_params(params: Mapping[str, Any]) -> dict[str, int | str]:
    """Keep only known numeric fields and fixed exception categories."""
    safe: dict[str, int | str] = {}
    for key, value in params.items():
        if key == "file_ordinal" and _is_int(value) and value >= 0:
            safe[key] = value
        elif key == "exit" and _is_int(value):
            safe[key] = value
        elif key == "error" and isinstance(value, str) and value in _ERROR_TYPES:
            safe[key] = value
        elif key in ("file", "hand") and _is_int(value) and value >= 0:
            safe[key] = value
        elif key == "case" and isinstance(value, str) and value in ("M02", "M04"):
            safe[key] = value
        elif key == "field" and isinstance(value, str) and value in _DESCRIPTOR_FIELDS:
            safe[key] = value
    return safe


def safe_phase(phase: str) -> str:
    return phase if isinstance(phase, str) and phase in _PHASES else "working"


def is_code(code: str) -> bool:
    return isinstance(code, str) and code in _CODES


def _allowed_params(code: str) -> frozenset[str]:
    if code in _ORDINAL_CODES:
        return frozenset({"file_ordinal"})
    if code in _PACKAGE_FILE_CODES:
        return frozenset({"file"})
    if code in _PACKAGE_WINDOW_CODES:
        return frozenset({"file", "case"})
    return {
        "worker.internal": frozenset({"error"}),
        "worker.crashed": frozenset({"exit"}),
        "package.revalidation_failed": frozenset({"file", "hand"}),
        "package.descriptor_rejected": frozenset({"field"}),
    }.get(code, frozenset())


def _valid(message: Mapping[str, Any]) -> bool:
    kind = message["type"]
    if kind == "progress":
        ordinal = message["file_ordinal"]
        return (
            isinstance(message["phase"], str)
            and message["phase"] in _PHASES
            and _is_int(message["done"])
            and _is_int(message["total"])
            and 0 <= message["done"] <= message["total"]
            and (ordinal is None or (_is_int(ordinal) and ordinal >= 0))
        )
    if kind == "completed":
        return isinstance(message["digest"], str) and bool(_DIGEST.fullmatch(message["digest"]))
    if kind == "failed":
        params = message["params"]
        return (
            isinstance(message["code"], str)
            and is_code(message["code"])
            and isinstance(params, dict)
            and safe_params(params) == params
            and set(params) <= _allowed_params(message["code"])
        )
    return True


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError
        result[key] = value
    return result


def decode(line: bytes, job: str) -> dict[str, Any]:
    """One status or cancel line of job ``job``, checked field by field."""
    try:
        if len(line) > MAX_STATUS_LINE:
            raise ProtocolError
        message = json.loads(line, object_pairs_hook=_unique_object)
        kind = message["type"]
        expected = {"v", "job", "type"} | _FIELDS[kind]
        if (
            set(message) != expected
            or not _is_int(message["v"])
            or message["v"] != VERSION
            or message["job"] != job
            or not _valid(message)
        ):
            raise ProtocolError
    except (ValueError, TypeError, KeyError):
        raise ProtocolError from None
    return message


class Lines:
    """Reassemble lines from arbitrary fragments."""

    def __init__(self, limit: int | None = None) -> None:
        self.pending = bytearray()
        self._limit = limit

    def feed(self, data: bytes) -> list[bytes]:
        self.pending += data
        *lines, rest = bytes(self.pending).split(b"\n")
        self.pending = bytearray(rest)
        if self._limit is not None and any(len(line) > self._limit for line in (*lines, rest)):
            raise ProtocolError
        return lines
