"""Bounded content revisions for manually previewed history files."""

import hashlib
import os
from pathlib import Path

MAX_PREVIEW_FILE_BYTES = 32 * 1024 * 1024


class SourceRevisionChanged(ValueError):
    """The bytes available for import no longer match the preview."""


def _stamp(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def read_preview_source(path):
    """Read one stable snapshot and return its metadata and content digest."""
    path = Path(path)
    with path.open("rb") as stream:
        before = _stamp(os.fstat(stream.fileno()))
        data = stream.read(MAX_PREVIEW_FILE_BYTES + 1)
        after = _stamp(os.fstat(stream.fileno()))
    if before != after or after != _stamp(path.stat()):
        raise ValueError("The source changed while it was being read")
    if len(data) > MAX_PREVIEW_FILE_BYTES:
        raise OverflowError("The source exceeds the preview limit")
    return (*after, hashlib.sha256(data).hexdigest()), data


def file_stamp(path):
    return read_preview_source(path)[0]
