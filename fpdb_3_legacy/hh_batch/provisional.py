"""Private, read-only hand index for the in-flight contributor preview.

The index is published last. A job owns the directory and its cleanup. Entries
refer to the exact transformed bytes that the worker will validate next.
"""

from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

from . import staging
from .contracts import BatchError, BatchOptions, HandEntry, PreviewResult, Profile, SourceItem

_HEADER = struct.Struct(">8sQ32s32s")
_ROW = struct.Struct(">QQQ")
_MAGIC = b"FPDBPV01"


@dataclass(frozen=True)
class Reuse:
    """Private, in-memory scope for another time-shift preview of the same inputs."""

    sources: tuple[tuple[int, str, str, str], ...] = field(repr=False)
    mapping: dict[str, dict[str, str]] = field(repr=False)
    hero: str | None = field(default=None, repr=False)


def _sources(items: tuple[SourceItem, ...]) -> tuple[tuple[int, str, str, str], ...]:
    return tuple((item.ordinal, str(item.path.absolute()), item.status.value, item.sha256) for item in items)


def capture(preview: PreviewResult | None) -> Reuse | None:
    if (preview is None or not preview.report.ready or preview.options.profile is not Profile.CONTRIBUTOR
            or preview.options.mapping_path is not None):
        return None
    return Reuse(_sources(preview.items), {kind: dict(table) for kind, table in preview.mapping.items()},
                 preview.options.hero)


def to_json(reuse: Reuse) -> dict:
    return {"sources": reuse.sources, "mapping": reuse.mapping, "hero": reuse.hero}


def from_json(data: dict) -> Reuse:
    try:
        if set(data) != {"sources", "mapping", "hero"}:
            raise ValueError
        sources = tuple(tuple(row) for row in data["sources"])
        mapping = data["mapping"]
        if any(len(row) != 4 for row in sources):
            raise ValueError
        if any(not isinstance(row[0], int) or isinstance(row[0], bool)
               or not all(isinstance(v, str) for v in row[1:]) for row in sources):
            raise ValueError
        if not isinstance(mapping, dict) or set(mapping) - {"names", "hand", "tournament", "table", "time_shift", "identity_site"}:
            raise ValueError
        if any(not isinstance(table, dict) or not all(isinstance(k, str) and isinstance(v, str)
               for k, v in table.items()) for table in mapping.values()):
            raise ValueError
        if data["hero"] is not None and not isinstance(data["hero"], str):
            raise ValueError
        return Reuse(sources, mapping, data["hero"])
    except (TypeError, ValueError, KeyError):
        raise BatchError("privacy.unsupported_options") from None


def restore(reuse: Reuse, options: BatchOptions, items: tuple[SourceItem, ...]) -> dict[str, dict[str, str]]:
    if options.profile is not Profile.CONTRIBUTOR or options.mapping_path is not None or options.hero != reuse.hero:
        raise BatchError("privacy.unsupported_options")
    if _sources(items) != reuse.sources:
        raise BatchError("save.source_changed")
    return {kind: dict(table) for kind, table in reuse.mapping.items()}


def policy_revision(aliases: dict[str, str], seconds: int) -> bytes:
    """Bind the snapshot to the resolved batch identities and time shift."""
    data = json.dumps([aliases, seconds], sort_keys=True, ensure_ascii=True).encode("ascii")
    return hashlib.sha256(data).digest()


def publish(directory: Path, ordinal: int, data: bytes, ranges: list[tuple[int, int]],
            source_sha256: str, revision: bytes) -> bool:
    """Publish a complete private index after writing the corresponding bytes."""
    if not ranges:
        return False
    records = bytearray()
    previous = units = 0
    for start, end in ranges:
        units += len(data[previous:start].decode("utf-8").encode("utf-16-le")) // 2
        records.extend(_ROW.pack(start, end, units))
        previous = start
    header = _HEADER.pack(_MAGIC, len(ranges), bytes.fromhex(source_sha256), revision)
    output = directory / f"{ordinal}.txt"
    index = directory / f"{ordinal}.idx"
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        staging.write_private(output, data)
        staging.write_private(index, header + records)
    except OSError:
        try:
            output.unlink(missing_ok=True)
            index.unlink(missing_ok=True)
        except OSError:
            pass  # The job owner will reclaim the private directory.
        return False  # The full batch can still be validated without a local preview.
    return True


def count(directory: Path, ordinal: int) -> int:
    """Read only the fixed-size header. An incomplete index is unavailable."""
    if ordinal < 0:
        return 0
    try:
        with (directory / f"{ordinal}.idx").open("rb") as stream:
            magic, size, _, _ = _HEADER.unpack(stream.read(_HEADER.size))
        return size if magic == _MAGIC else 0
    except (OSError, struct.error):
        return 0


def entry(directory: Path, ordinal: int, number: int) -> HandEntry | None:
    """Read one index row in constant time without parsing source text."""
    if ordinal < 0 or number < 1:
        return None
    try:
        with (directory / f"{ordinal}.idx").open("rb") as stream:
            magic, size, _, _ = _HEADER.unpack(stream.read(_HEADER.size))
            if magic != _MAGIC or number > size:
                return None
            stream.seek(_HEADER.size + (number - 1) * _ROW.size)
            start, end, units = _ROW.unpack(stream.read(_ROW.size))
        if start >= end:
            return None
        return HandEntry(ordinal, number, "", start, end, units)
    except (OSError, struct.error, OverflowError):
        return None
