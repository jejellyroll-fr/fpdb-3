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

_PHASE = re.compile(r"[a-z_]{1,20}")
_CODE = re.compile(r"[a-z_]+\.[a-z0-9_]+")
_WORD = re.compile(r"[A-Za-z0-9_]{1,64}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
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
    """Counts and field names only."""
    return {
        key: value
        for key, value in params.items()
        if _WORD.fullmatch(key) and (_is_int(value) or (isinstance(value, str) and _WORD.fullmatch(value)))
    }


def safe_phase(phase: str) -> str:
    return phase if _PHASE.fullmatch(phase) else "working"


def is_code(code: str) -> bool:
    return bool(_CODE.fullmatch(code))


def _valid(message: Mapping[str, Any]) -> bool:
    kind = message["type"]
    if kind == "progress":
        ordinal = message["file_ordinal"]
        return (
            isinstance(message["phase"], str)
            and bool(_PHASE.fullmatch(message["phase"]))
            and _is_int(message["done"])
            and _is_int(message["total"])
            and (ordinal is None or _is_int(ordinal))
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
        )
    return True


def decode(line: bytes, job: str) -> dict[str, Any]:
    """One status or cancel line of job ``job``, checked field by field."""
    try:
        message = json.loads(line)
        kind = message["type"]
        expected = {"v", "job", "type"} | _FIELDS[kind]
        if set(message) != expected or message["v"] != VERSION or message["job"] != job or not _valid(message):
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
