"""Bounded, session-only review of parser failures from one bulk import.

The review never writes hand histories. Source files are verified before a
whole-file fallback is opened. Inspired by vroomster, fpdb-3 fork PR #1.
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path

MAX_RECORDS = 200
MAX_HAND_BYTES = 1024 * 1024
MAX_BATCH_BYTES = 16 * 1024 * 1024
MAX_FILE_BYTES = 16 * 1024 * 1024


def source_stamp(path: Path) -> tuple[int, int, int, int] | None:
    try:
        stat = path.stat()
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns
    except OSError:
        return None


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class ReviewItem:
    source: Path
    site: str
    index: int | None
    kind: str
    text: str | None
    stamp: tuple[int, int, int, int] | None
    digest: str | None

    def verified_path(self, directories: tuple[Path, ...] = ()) -> Path | None:
        result = self.read_verified(directories)
        return result[0] if result else None

    def read_verified(self, directories: tuple[Path, ...] = ()) -> tuple[Path, bytes] | None:
        candidates = [self.source]
        for directory in directories:
            moved = directory / self.source.name
            candidates.extend((moved, moved / self.source.name))
        for path in candidates:
            stamp = source_stamp(path)
            if stamp is None or self.digest is None:
                continue
            if stamp[2] > MAX_FILE_BYTES or self.stamp is None or stamp[2] != self.stamp[2]:
                continue
            try:
                with path.open("rb") as stream:
                    data = stream.read(MAX_FILE_BYTES + 1)
                if (
                    len(data) <= MAX_FILE_BYTES
                    and hashlib.sha256(data).hexdigest() == self.digest
                    and source_stamp(path) == stamp
                ):
                    return path, data
            except OSError:
                continue
        return None


class ImportReviewBatch:
    """One writer during import, immutable snapshots for the UI after completion."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[ReviewItem] = []
        self._bytes = 0
        self.omitted = 0

    def accepts_entry(self) -> bool:
        """Avoid reading and hashing files once the single import writer fills the batch."""
        with self._lock:
            if len(self._items) >= MAX_RECORDS:
                self.omitted += 1
                return False
            return True

    def add(
        self,
        source: Path,
        site: str,
        index: int | None,
        kind: str,
        text: str | None,
        stamp: tuple[int, int, int, int] | None,
        digest: str | None,
    ) -> None:
        size = len(text.encode("utf-8", errors="replace")) if text else 0
        with self._lock:
            if len(self._items) >= MAX_RECORDS:
                self.omitted += 1
                return
            if size > MAX_HAND_BYTES or self._bytes + size > MAX_BATCH_BYTES:
                text = None  # verified whole-file fallback
                size = 0
                self.omitted += 1
            self._items.append(ReviewItem(source, site, index, kind, text, stamp, digest))
            self._bytes += size

    def items(self) -> tuple[ReviewItem, ...]:
        with self._lock:
            return tuple(self._items)
