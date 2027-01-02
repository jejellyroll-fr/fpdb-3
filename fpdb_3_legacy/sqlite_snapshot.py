"""Checks for closed standalone SQLite snapshots used by read-only previews."""

from pathlib import Path

SQLITE_HEADER = b"SQLite format 3\x00"


class SnapshotSidecarError(ValueError):
    """A sidecar prevents a trustworthy immutable snapshot read."""


def snapshot_stamp(path: Path) -> tuple[int, int, int, int, int]:
    """Reject sidecars and identify changes to the selected snapshot."""
    for suffix in ("-wal", "-journal", "-shm"):
        sidecar = Path(str(path) + suffix)
        if sidecar.is_symlink():
            raise SnapshotSidecarError("Snapshot has a SQLite sidecar")
        if not sidecar.exists():
            continue
        if suffix in ("-wal", "-journal") and sidecar.stat().st_size:
            raise SnapshotSidecarError("Snapshot has a nonempty journal or WAL")
        raise SnapshotSidecarError("Snapshot has a SQLite sidecar")
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
