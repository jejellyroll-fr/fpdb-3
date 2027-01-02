"""Private staging and safe publication of a bulk anonymization batch (#1626).

One job owns one private directory and holds a lock on it for as long as it
lives, so a later run can tell a directory left by a killed process from one
still in use. Publication never overwrites: the batch is copied next to the
destination and renamed into a name that did not exist, or nothing appears.

Errors carry a reason code only: no path, name or file content. Nothing here
imports a converter or the configuration, so the GUI process may use it.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import hashlib
import json
import logging
import os
import secrets
import shutil
import stat
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path

from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchReport,
    FileState,
    InputStatus,
    PreviewResult,
    Profile,
)

REPO = Path(__file__).resolve().parents[2]
MAPPING_FORMAT = "fpdb-hh-batch-map/1"
# Anything created outside a job directory starts with this, so a sweep can
# never be talked into removing something else.
PARTIAL_PREFIX = ".fpdb-anon-"

# "time_shift" holds the date shift of the engine, so a later run reuses it.
_KINDS = ("names", "tokens", "hand", "tournament", "table", "time_shift", "identity_site")
_DEVELOPER_KINDS = ("names", "tokens")
_HERO_ALIAS = "hero"
_INPUTS = ".inputs.json"
_JOURNAL = ".partials"
_TRANSACTION = ".publication.json"
_COMMITTED = ".publication.done"
_UNSAFE_CHARS = frozenset('<>:"/\\|?*')
_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))]
)


# -- locks ------------------------------------------------------------------

def _lock_windows(handle: int, *, blocking: bool) -> bool:
    import msvcrt

    while True:
        os.lseek(handle, 0, os.SEEK_SET)
        try:
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        except OSError as error:
            # Only a competing lock is retryable. Invalid handles and other
            # failures must reach the caller instead of hanging the worker.
            if error.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            if not blocking:
                return False
            time.sleep(0.05)
        else:
            return True


if sys.platform == "win32":
    _lock = _lock_windows
else:
    import fcntl

    def _lock(handle: int, *, blocking: bool) -> bool:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            return False
        return True


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    handle = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        _lock(handle, blocking=True)
        yield
    finally:
        os.close(handle)


# -- job directories ---------------------------------------------------------


def staging_root() -> Path:
    """The per-user folder of every job, private to that user."""
    uid = os.getuid() if hasattr(os, "getuid") else None
    root = Path(tempfile.gettempdir()) / ("fpdb-hh-anon" if uid is None else f"fpdb-hh-anon-{uid}")
    try:
        with contextlib.suppress(FileExistsError):
            root.mkdir(mode=0o700)
        info = os.lstat(root)
        # Someone else's folder, or a link, in a shared temp directory.
        if not stat.S_ISDIR(info.st_mode) or (uid is not None and info.st_uid != uid):
            raise BatchError("worker.staging_unavailable")
        root.chmod(0o700)
    except OSError:
        raise BatchError("worker.staging_unavailable") from None
    return root


def lock_path(job_dir: Path) -> Path:
    return job_dir.parent / f"{job_dir.name}.lock"


def _job_root(stage: Path | None) -> Path | None:
    """Find the shared root of a managed job, if this is a managed stage."""
    if stage is None or stage.name != "stage":
        return None
    name = stage.parent.name
    root = stage.parent.parent
    root_name = root.name
    valid_root = root_name == "fpdb-hh-anon" or (
        root_name.startswith("fpdb-hh-anon-") and root_name.removeprefix("fpdb-hh-anon-").isdigit()
    )
    if valid_root and len(name) == 20 and name.startswith("job-") and all(c in "0123456789abcdef" for c in name[4:]):
        return root
    return None


class Job:
    """A private job directory, locked until :meth:`release`."""

    def __init__(self, path: Path, handle: int) -> None:
        self.path = path
        self.stage = path / "stage"
        self.data = path / "data"
        self.tmp = path / "tmp"
        self._handle: int | None = handle

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            with _locked(self.path.parent / ".guard"):
                # Another caller may have released the job while we waited.
                if self._handle is None:
                    return
                removed = _purge(self.path)
                os.close(self._handle)
                self._handle = None
                if not removed:
                    raise BatchError("worker.cleanup_failed")
                lock_path(self.path).unlink(missing_ok=True)
        except OSError:
            raise BatchError("worker.cleanup_failed") from None


def create_job() -> Job:
    """A new job directory; directories abandoned by dead processes are removed first."""
    root = staging_root()
    try:
        with _locked(root / ".guard"):
            try:
                _sweep(root)
            except BatchError:
                # An unverifiable old job must not prevent unrelated new jobs.
                logging.getLogger(__name__).warning("worker.cleanup_failed")
            path = root / f"job-{secrets.token_hex(8)}"
            handle = os.open(lock_path(path), os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            job = Job(path, handle)
            created = False
            try:
                _lock(handle, blocking=True)
                job.path.mkdir(mode=0o700)
                created = True
                for directory in (job.stage, job.data, job.tmp):
                    directory.mkdir(mode=0o700)
            except OSError:
                # Only remove a directory created by this attempt. If cleanup
                # fails, leave it for the next guarded sweep.
                if created:
                    shutil.rmtree(job.path, ignore_errors=True)
                os.close(handle)
                if not created or not job.path.exists():
                    with contextlib.suppress(OSError):
                        lock_path(path).unlink(missing_ok=True)
                raise
    except OSError:
        raise BatchError("worker.staging_unavailable") from None
    return job


def sweep_stale() -> int:
    """Remove what killed processes left behind; returns how many jobs."""
    root = staging_root()
    with _locked(root / ".guard"):
        return _sweep(root)


def abandoned(job_dir: Path) -> bool:
    """Whether no live process holds this job any more (also asked by its worker)."""
    try:
        handle = os.open(lock_path(job_dir), os.O_RDWR)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        try:
            return _lock(handle, blocking=False)
        except OSError:
            return False
    finally:
        os.close(handle)


def discard(job_dir: Path) -> bool:
    """Remove an abandoned job under the sweep guard, preserving active jobs."""
    with _locked(job_dir.parent / ".guard"):
        if not abandoned(job_dir):
            return False
        _discard_unlocked(job_dir)
        return True


def _discard_unlocked(job_dir: Path) -> None:
    if not _purge(job_dir):
        raise BatchError("worker.cleanup_failed")
    try:
        lock_path(job_dir).unlink(missing_ok=True)
    except OSError:
        raise BatchError("worker.cleanup_failed") from None


def _sweep(root: Path) -> int:
    removed = 0
    failed = False
    for name in {entry.name.removesuffix(".lock") for entry in root.glob("job-*")}:
        if abandoned(root / name):
            try:
                _discard_unlocked(root / name)
            except BatchError:
                failed = True
            else:
                removed += 1
    if failed:
        raise BatchError("worker.cleanup_failed")
    return removed


def _identity(path: Path) -> list[int] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return [info.st_dev, info.st_ino]


def _stamp(path: Path) -> list[int] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise OSError("not a regular file")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _tree(path: Path) -> dict[str, list[int]]:
    result: dict[str, list[int]] = {}
    for entry in path.iterdir():
        stamp = _stamp(entry)
        if stamp is None:
            raise OSError("file disappeared")
        result[entry.name] = stamp
    return result


def _receipt_done(stage: Path, record: Mapping[str, object]) -> bool:
    try:
        return (stage / _COMMITTED).read_text(encoding="ascii") == record["id"]
    except FileNotFoundError:
        return False


def _independent_recovery(stage: Path) -> bool:
    """Completed receipts and publications without mappings need no mapping lock."""
    try:
        record = json.loads((stage / _TRANSACTION).read_text(encoding="utf-8"))
        return record["mapping"] is None or _receipt_done(stage, record)
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _committed_record(stage: Path, record: Mapping[str, object]) -> bool:
    """Check a receipt using filesystem metadata only."""
    destination = Path(str(record["destination"]))
    if _identity(destination) != record["identity"] or _tree(destination) != record["tree"]:
        return False
    mapping = record["mapping"]
    if mapping is None or _receipt_done(stage, record):
        return True
    if not _matches_stamp(Path(str(mapping)), record["mapping_new"]):
        return False
    backup = record.get("mapping_backup")
    return backup is None or _matches_stamp(Path(str(backup)), record["mapping_old"])


def publication_committed(stage: Path) -> bool:
    """Whether publication completed despite a missing worker acknowledgement."""
    try:
        record = json.loads((stage / _TRANSACTION).read_text(encoding="utf-8"))
        return _committed_record(stage, record)
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _recover_transaction(stage: Path) -> bool:
    """Finish or withdraw a publication only when its recorded identities agree."""
    transaction = stage / _TRANSACTION
    try:
        record = json.loads(transaction.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    try:
        partial = Path(record["partial"])
        destination = Path(record["destination"])
        identity = record["identity"]
        if not partial.name.startswith(PARTIAL_PREFIX) or not identity or not identity[1]:
            raise ValueError("invalid publication identity")
        _check_withdrawn_tree(partial, identity, record["tree"])
        committed = _committed_record(stage, record)
        if _identity(partial) != identity:
            if _identity(destination) != identity:
                raise ValueError("publication identity changed")
            if not committed:
                if record["mapping"] is None:
                    raise ValueError("publication identity changed")
                _withdraw_publication(destination, partial, identity, record["tree"])
        if not committed:
            _restore_displaced_mapping(record)
        transaction.unlink()
        (stage / _COMMITTED).unlink(missing_ok=True)
    except (OSError, ValueError, TypeError, KeyError, IndexError, BatchError):
        return False
    return True


def _check_withdrawn_tree(partial, identity, tree):
    """Keep edits made after an interrupted withdrawal."""
    if _identity(partial) == identity and _tree(partial) != tree:
        raise ValueError("withdrawn publication changed")


def _restore_displaced_mapping(record):
    """Restore a moved mapping only into a vacant name; retain it on conflict."""
    backup = record.get("mapping_backup")
    if not backup:
        return False
    backup = Path(backup)
    if not os.path.lexists(backup):
        return False
    mapping = Path(record["mapping"])
    if os.path.lexists(mapping):
        # Older recovery could have stopped between link and unlink.
        if not mapping.is_symlink() and not backup.is_symlink() and mapping.samefile(backup):
            previous = record.get("mapping_old")
            if previous is None or not _matches_stamp(backup, previous) or not _matches_stamp(mapping, previous):
                raise ValueError("restored mapping changed")
            backup.unlink()
            return True
        raise ValueError("mapping name occupied")
    previous = record.get("mapping_old")
    if previous is None or not _matches_stamp(backup, previous):
        raise ValueError("displaced mapping changed")
    _publish_directory(backup, mapping)
    if not _matches_stamp(mapping, previous):
        raise ValueError("restored mapping changed")
    return True


def _matches_stamp(path, expected):
    try:
        return _stamp(path) == expected
    except OSError:
        return False


def _withdraw_publication(destination, partial, identity, tree):
    if _identity(destination) != identity or _tree(destination) != tree:
        raise BatchError("save.rollback_failed")
    source, target = destination, partial
    _publish_directory(source, target)
    if _tree(partial) != tree:
        # A writer changed the directory during withdrawal. Put it back
        # without replacing anything that appeared at the destination.
        _publish_directory(partial, destination)
        raise BatchError("save.rollback_failed")


def _begin_transaction(
    stage: Path,
    partial: Path,
    destination: Path,
    mapping: Path | None,
    mapping_temp: Path | None,
    previous: list[int] | None,
) -> None:
    identity = _identity(partial)
    mapping_new = _stamp(mapping_temp) if mapping_temp is not None else None
    if identity is None or not identity[1] or (mapping is not None and (mapping_new is None or not mapping_new[1])):
        raise BatchError("save.staging_invalid")
    record = {
        "id": secrets.token_hex(16),
        "partial": str(partial),
        "destination": str(destination),
        "mapping": str(mapping) if mapping is not None else None,
        "identity": identity,
        "mapping_new": mapping_new,
        "mapping_old": previous,
        "mapping_backup": str(mapping_temp.parent / "previous-private.json")
        if mapping_temp is not None and previous is not None else None,
        "tree": _tree(partial),
    }
    temporary = stage / (".publication-" + secrets.token_hex(8))
    write_private(temporary, json.dumps(record).encode("ascii"))
    try:
        # A previous interrupted transaction must be recovered first.
        if (stage / _TRANSACTION).exists():
            raise BatchError("save.rollback_failed")
        os.rename(temporary, stage / _TRANSACTION)
    finally:
        temporary.unlink(missing_ok=True)


def _mark_committed(stage: Path) -> None:
    record = json.loads((stage / _TRANSACTION).read_text(encoding="utf-8"))
    write_private(stage / _COMMITTED, record["id"].encode("ascii"))


def _check_pending_mapping(mapping: Path, own_stage: Path) -> None:
    """Prevent a later writer from obscuring an interrupted mapping replacement."""
    root = _job_root(own_stage) or staging_root()
    for transaction in root.glob(f"job-*/stage/{_TRANSACTION}"):
        if transaction.parent == own_stage:
            continue
        try:
            record = json.loads(transaction.read_text(encoding="utf-8"))
            previous = record["mapping"]
            same = previous is not None and _same_mapping(Path(previous), mapping)
            pending = same and not _receipt_done(transaction.parent, record)
        except FileNotFoundError:
            continue  # Another job finished cleaning up.
        except (OSError, ValueError, TypeError, KeyError):
            raise BatchError("save.mapping_conflict") from None
        if pending:
            raise BatchError("save.mapping_conflict")


def _same_mapping(first: Path, second: Path) -> bool:
    try:
        return first.samefile(second)
    except OSError:
        # Conservative on case-insensitive volumes, including when not yet created.
        return str(first.resolve()).casefold() == str(second.resolve()).casefold()


def _recover_for_purge(job_dir: Path, stage: Path) -> bool:
    if (stage / _TRANSACTION).exists() and _independent_recovery(stage):
        if not _recover_transaction(stage):
            return False
    elif (stage / _TRANSACTION).exists():
        # A different save may be using the same mapping. Never wait here on
        # the GUI thread or recover while another publication holds the lock.
        try:
            handle = os.open(job_dir.parent / ".mapping.lock", os.O_RDWR | os.O_CREAT, 0o600)
            try:
                if not _lock(handle, blocking=False) or not _recover_transaction(stage):
                    return False
            finally:
                os.close(handle)
        except OSError:
            return False
    return True


def clear_partials(stage: Path) -> bool:
    """Remove only journaled temporary paths whose identities still match."""
    try:
        journaled = (stage / _JOURNAL).read_text(encoding="utf-8")
    except FileNotFoundError:
        journaled = ""
    except (OSError, ValueError):
        return False
    try:
        for line in journaled.splitlines():
            entry = json.loads(line)
            if isinstance(entry, str):
                # Legacy records cannot prove ownership of a path.
                if Path(entry).name.startswith(PARTIAL_PREFIX) and Path(entry).exists():
                    return False
                continue
            partial = Path(entry["path"])
            if partial.name.startswith(PARTIAL_PREFIX) and _identity(partial) == entry["identity"]:
                _remove(partial)
                if _identity(partial) == entry["identity"]:
                    return False
    except (OSError, ValueError, TypeError, KeyError):
        return False
    return True


def _purge(job_dir: Path) -> bool:
    stage = job_dir / "stage"
    if not _recover_for_purge(job_dir, stage) or not clear_partials(stage):
        return False
    try:
        if job_dir.exists():
            shutil.rmtree(job_dir)
    except OSError:
        return False
    return not job_dir.exists()


def _remove(path: Path) -> None:
    if not path.is_symlink() and path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def journal(stage: Path, partial: Path) -> None:
    """Atomically record a temporary copy so interruption preserves prior entries."""
    identity = _identity(partial)
    if identity is None:
        raise OSError("Temporary copy disappeared")
    entry = (json.dumps({"path": str(partial), "identity": identity}) + "\n").encode("utf-8")
    target = stage / _JOURNAL
    with _locked(stage / (_JOURNAL + ".lock")):
        previous = target.read_bytes() if target.exists() else b""
        descriptor, name = tempfile.mkstemp(prefix=_JOURNAL + "-", dir=stage)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(previous)
                handle.write(entry)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def record_inputs(stage: Path, paths: Iterable[Path]) -> None:
    """Remember what the user selected: publication must stay out of it."""
    write_private(stage / _INPUTS, json.dumps([str(path) for path in paths]).encode("ascii"))


def write_private(path: Path, data: bytes) -> None:
    """Create ``path``, which must not exist, readable by its owner only."""
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(handle, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


# -- checks -----------------------------------------------------------------


def safe_output_name(name: str) -> bool:
    """A bare file name every supported platform can create."""
    return (
        bool(name)
        and name[0] != "."
        and name[-1] not in ". "
        and not any(char in _UNSAFE_CHARS or ord(char) < 32 for char in name)
        and name.split(".")[0].upper() not in _RESERVED_NAMES
    )


def output_name_key(name: str) -> str:
    """Compare output names consistently across case and Unicode normalization."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def _inside(path: Path, root: Path) -> bool:
    """``path`` is ``root`` or lies below it, through links and case-insensitive names."""
    resolved = path.resolve()
    for candidate in (resolved, *resolved.parents):
        with contextlib.suppress(OSError):
            if os.path.samefile(candidate, root):
                return True
    return False


def _input_roots(preview: PreviewResult) -> list[Path]:
    assert preview.staging_dir is not None  # nosec B101
    record = preview.staging_dir / _INPUTS
    if not record.exists():
        # A preview built without the client: the folders holding the sources.
        return [item.path.parent for item in preview.items]
    try:
        return [Path(path) for path in json.loads(record.read_bytes())]
    except (OSError, ValueError, TypeError):
        raise BatchError("save.staging_invalid") from None


def check_destination(preview: PreviewResult, destination: Path) -> Path:
    """The real path ``destination`` will be created at, or why it must not be."""
    if preview.staging_dir is None:
        raise BatchError("save.staging_invalid")
    try:
        target = Path(destination).absolute()
        if target.name in ("", ".."):
            raise BatchError("save.destination_unsafe")
        target = target.parent.resolve() / target.name
        # Not even an empty folder or a dangling link may be there.
        if os.path.lexists(target):
            raise BatchError("save.destination_exists")
        if not target.parent.is_dir():
            raise BatchError("save.destination_unavailable")
        if any(_inside(target, root) for root in _input_roots(preview)):
            raise BatchError("save.destination_inside_input")
        root = _job_root(preview.staging_dir) or staging_root()
        if _inside(target, root) or (preview.staging_dir is not None and _inside(target, preview.staging_dir)):
            raise BatchError("save.destination_unsafe")
    except PermissionError:
        raise BatchError("save.permission_denied") from None
    except (OSError, ValueError, RuntimeError):
        raise BatchError("save.destination_unavailable") from None
    return target


def _check_cancel(should_cancel: Callable[[], bool] | None) -> None:
    if should_cancel is not None and should_cancel():
        raise BatchError("worker.cancelled")


def _source_digest(path: Path, should_cancel: Callable[[], bool] | None) -> str:
    """Hash a bounded regular file without blocking on a substituted FIFO."""
    from fpdb_3_legacy.hh_batch.inventory import MAX_FILE_SIZE

    def identity(info: os.stat_result) -> tuple[int, ...]:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_FILE_SIZE:
            raise OSError("invalid source")
        digest = hashlib.sha256()
        remaining = before.st_size
        while remaining:
            _check_cancel(should_cancel)
            block = os.read(fd, min(1 << 20, remaining))
            if not block:
                raise OSError("source truncated")
            digest.update(block)
            remaining -= len(block)
        if os.read(fd, 1) or identity(before) != identity(os.fstat(fd)):
            raise OSError("source changed")
        if identity(before) != identity(path.stat()):
            raise OSError("source replaced")
    finally:
        os.close(fd)
    return digest.hexdigest()


def check_sources(preview: PreviewResult, *, should_cancel: Callable[[], bool] | None = None) -> None:
    """Every source must still hold the bytes that were reviewed."""
    for item in preview.items:
        _check_cancel(should_cancel)
        if item.status is not InputStatus.SUPPORTED:
            continue
        try:
            digest = _source_digest(item.path, should_cancel)
        except OSError:
            raise BatchError("save.source_changed", file_ordinal=item.ordinal) from None
        if digest != item.sha256:
            raise BatchError("save.source_changed", file_ordinal=item.ordinal)


def read_validated_outputs(
    preview: PreviewResult, *, should_cancel: Callable[[], bool] | None = None
) -> list[tuple[str, bytes]]:
    """The reviewed outputs, as the very bytes that will be published."""
    if not preview.report.ready:
        raise BatchError("save.not_ready")
    if preview.staging_dir is None:
        raise BatchError("save.staging_invalid")
    validated = [result for result in preview.report.files if result.state is FileState.VALIDATED]
    supported = sorted(item.ordinal for item in preview.items if item.status is InputStatus.SUPPORTED)
    if supported != sorted(result.ordinal for result in validated):
        raise BatchError("save.incomplete_batch")
    outputs: list[tuple[str, bytes]] = []
    taken: set[str] = set()
    for result in validated:
        _check_cancel(should_cancel)
        if not safe_output_name(result.output_name):
            raise BatchError("save.unsafe_name", file_ordinal=result.ordinal)
        key = output_name_key(result.output_name)
        if key in taken:
            raise BatchError("save.name_collision", file_ordinal=result.ordinal)
        taken.add(key)
        data = _read_output(preview, result.ordinal, result.output_name, should_cancel)
        outputs.append((result.output_name, data))
    return outputs


def _read_output(preview: PreviewResult, ordinal: int, name: str, should_cancel: Callable[[], bool] | None) -> bytes:
    assert preview.staging_dir is not None  # nosec B101
    staged = preview.staging_dir / "out" / name

    def identity(info: os.stat_result) -> tuple[int, ...]:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    try:
        before = os.lstat(staged)
        if not stat.S_ISREG(before.st_mode):
            raise BatchError("save.staging_invalid", file_ordinal=ordinal)
        # A path can be replaced after lstat. Do not follow links or block on
        # a substituted FIFO, and read only the size we actually inspected.
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(staged, flags)
        try:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or identity(opened) != identity(before):
                raise BatchError("save.staging_invalid", file_ordinal=ordinal)
            blocks = []
            remaining = opened.st_size
            while remaining:
                _check_cancel(should_cancel)
                block = os.read(fd, min(1 << 20, remaining))
                if not block:
                    raise BatchError("save.staging_changed", file_ordinal=ordinal)
                blocks.append(block)
                remaining -= len(block)
            if (
                os.read(fd, 1)
                or identity(os.fstat(fd)) != identity(opened)
                or identity(os.lstat(staged)) != identity(opened)
            ):
                raise BatchError("save.staging_changed", file_ordinal=ordinal)
        finally:
            os.close(fd)
        data = b"".join(blocks)
    except OSError:
        raise BatchError("save.staging_invalid", file_ordinal=ordinal) from None
    if hashlib.sha256(data).hexdigest() != preview.output_sha256.get(ordinal):
        raise BatchError("save.staging_changed", file_ordinal=ordinal)
    return data


# -- private mapping ----------------------------------------------------------


def load_mapping(path: Path, profile: Profile) -> dict[str, dict[str, str]]:
    """The mapping kept at ``path``; empty when there is none yet.

    A contributor mapping carries :data:`MAPPING_FORMAT`; the developer fixture
    profile keeps the ``anonymize_hh`` file (#735). Anything else is refused,
    so it is neither reused nor overwritten.
    """
    path = Path(path)
    if not os.path.lexists(path):
        return {}
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise BatchError("save.mapping_unrelated")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise BatchError("save.mapping_unrelated") from None
    if not isinstance(data, dict):
        raise BatchError("save.mapping_unrelated")
    kinds: tuple[str, ...]
    if profile is Profile.CONTRIBUTOR:
        kinds = _KINDS
        recognised = data.pop("format", None) == MAPPING_FORMAT
    else:
        kinds = _DEVELOPER_KINDS
        recognised = "names" in data
    if not recognised or not all(
        kind in kinds and isinstance(table, dict) and all(isinstance(value, str) for value in table.values())
        for kind, table in data.items()
    ):
        raise BatchError("save.mapping_unrelated")
    return data


def _merged_mapping(
    old: Mapping[str, Mapping[str, str]], new: Mapping[str, Mapping[str, str]], profile: Profile
) -> bytes:
    """``old`` plus ``new``, as the file to write; an existing pair never changes."""
    contributor = profile is Profile.CONTRIBUTOR
    if contributor and old.get("names") and new.get("identity_site") and not old.get("identity_site"):
        # A mapping created after preview cannot acquire a site by assumption.
        raise BatchError("save.mapping_conflict")
    merged: dict[str, object] = {"format": MAPPING_FORMAT} if contributor else {}
    for kind in _KINDS if contributor else _DEVELOPER_KINDS:
        before, after = old.get(kind, {}), new.get(kind, {})
        if any(before.get(source, alias) != alias for source, alias in after.items()):
            raise BatchError("save.mapping_conflict")
        table = {**before, **after}
        if kind not in ("time_shift", "identity_site"):
            # Hero accounts intentionally share their display alias.
            aliases = [
                alias.casefold()
                for alias in table.values()
                if not (kind in _DEVELOPER_KINDS and alias.casefold() == _HERO_ALIAS)
            ]
            if len(aliases) != len(set(aliases)):
                raise BatchError("save.mapping_conflict")
        merged[kind] = table
    return (json.dumps(merged, indent=2) + "\n").encode("ascii")


def _mapping_target(preview: PreviewResult, destination: Path) -> Path:
    assert preview.options.mapping_path is not None  # nosec B101
    try:
        path = Path(preview.options.mapping_path).absolute()
        if path.is_symlink() or path.is_dir():
            raise BatchError("save.mapping_unsafe")
        path = path.parent.resolve() / path.name
        # The destination does not exist yet: compare names, ignoring case.
        folded = [part.casefold() for part in destination.parts]
        if [part.casefold() for part in path.parts[: len(folded)]] == folded:
            raise BatchError("save.mapping_unsafe")
        if any(_inside(path, root) for root in _input_roots(preview)):
            raise BatchError("save.mapping_inside_input")
        root = _job_root(preview.staging_dir) or staging_root()
        if (
            _inside(path, REPO)
            or _inside(path, root)
            or (preview.staging_dir is not None and _inside(path, preview.staging_dir))
        ):
            raise BatchError("save.mapping_unsafe")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    except (OSError, ValueError, RuntimeError):
        raise BatchError("save.mapping_failed") from None
    return path


# -- publication --------------------------------------------------------------


def make_partial_dir(stage: Path, destination: Path) -> Path:
    """A private temporary folder next to ``destination``, journaled in ``stage``."""
    partial = Path(tempfile.mkdtemp(prefix=f"{PARTIAL_PREFIX}partial-", dir=destination.parent))
    try:
        journal(stage, partial)
    except BaseException:
        # Nothing would ever find it again.
        try:
            _remove(partial)
        except OSError:
            raise BatchError("save.cleanup_failed") from None
        raise
    return partial


def _publish_directory(partial: Path, destination: Path) -> None:
    """Atomically rename without replacing a destination created concurrently."""
    if os.name == "nt":
        os.rename(partial, destination)  # refuses any existing target
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        rename = libc.renamex_np
        rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
        result = rename(os.fsencode(partial), os.fsencode(destination), 0x4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
        result = rename(-100, os.fsencode(partial), -100, os.fsencode(destination), 1)  # RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, "atomic publication unavailable")
    if result:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def publish_file(source: Path, destination: Path) -> None:
    """Move a private verified file to a vacant name atomically.

    The caller stages the file beside the destination on the same filesystem.
    Exclusive rename also works on filesystems without hard links.
    """
    try:
        _publish_directory(source, destination)
    except FileExistsError:
        raise BatchError("save.destination_exists") from None
    except PermissionError:
        raise BatchError("save.permission_denied") from None
    except OSError:
        raise BatchError("save.write_failed") from None


def commit(
    preview: PreviewResult,
    destination: Path,
    *,
    should_cancel: Callable[[], bool] | None = None,
    transaction_dir: Path | None = None,
) -> BatchReport:
    """Publish the reviewed batch at ``destination``, completely or not at all.

    The private mapping is written only when ``options.mapping_path`` asks for
    it; if it cannot be, the batch is withdrawn and the previous file is kept.
    """
    _check_cancel(should_cancel)
    outputs = read_validated_outputs(preview, should_cancel=should_cancel)
    target = check_destination(preview, destination)
    if preview.options.mapping_path is None:
        _publish(preview, outputs, target, None, b"", should_cancel, transaction_dir)
        return preview.report
    mapping_path = _mapping_target(preview, target)
    profile = preview.options.profile
    stage = transaction_dir or preview.staging_dir
    assert stage is not None  # nosec B101
    root = _job_root(stage) or staging_root()
    with _locked(root / ".mapping.lock"):
        _check_pending_mapping(mapping_path, stage)
        previous = _stamp(mapping_path)
        content = _merged_mapping(load_mapping(mapping_path, profile), preview.mapping, profile)
        _publish(preview, outputs, target, mapping_path, content, should_cancel, transaction_dir, previous)
    return preview.report


def _publish(
    preview: PreviewResult,
    outputs: list[tuple[str, bytes]],
    destination: Path,
    mapping_path: Path | None,
    mapping: bytes,
    should_cancel: Callable[[], bool] | None,
    transaction_dir: Path | None = None,
    previous: list[int] | None = None,
) -> None:
    stage = transaction_dir or preview.staging_dir
    assert stage is not None  # nosec B101
    partial: Path | None = None
    mapping_temp: Path | None = None
    failure = "save.write_failed"
    transaction_started = False
    published = False
    owned: list[tuple[Path, list[int] | None]] = []
    try:
        partial = make_partial_dir(stage, destination)
        owned.append((partial, _identity(partial)))
        _write_outputs(partial, outputs, should_cancel)
        if mapping_path is not None:
            failure = "save.mapping_failed"
            mapping_temp = _prepare_mapping(stage, mapping_path, mapping, owned)
            failure = "save.write_failed"
        _check_publish_sources(preview, should_cancel)
        # Publication is the commit point. Once it starts, finish the mapping
        # update or rollback before honoring cancellation.
        _check_cancel(should_cancel)
        if mapping_path is not None:
            assert mapping_temp is not None  # nosec B101
            failure = "save.mapping_failed"
            _check_mapping_stamp(mapping_path, previous)
        if mapping_path is not None or transaction_dir is not None:
            _begin_transaction(stage, partial, destination, mapping_path, mapping_temp, previous)
            transaction_started = True
        mapping_tree = _tree(partial) if mapping_path is not None else None
        _publish_directory(partial, destination)
        if mapping_path is not None:
            assert mapping_temp is not None  # nosec B101
            _install_mapping(mapping_temp, mapping_path, previous, partial, destination, owned[0][1], mapping_tree)
        published = True
        if mapping_path is not None:
            _mark_committed(stage)
    except FileExistsError:
        raise BatchError("save.destination_exists") from None
    except PermissionError:
        raise BatchError("save.permission_denied" if failure == "save.write_failed" else failure) from None
    except OSError:
        raise BatchError(failure) from None
    finally:
        # A worker keeps the receipt until its owner observes the exit.
        if transaction_started and not (published and transaction_dir is not None) and not _recover_transaction(stage):
            raise BatchError("save.rollback_failed")
        _remove_leftovers(owned)


def _install_mapping(mapping_temp, mapping_path, previous, partial, destination, identity, tree):
    try:
        _check_mapping_stamp(mapping_path, previous)
        if previous is not None:
            backup = mapping_temp.parent / "previous-private.json"
            _publish_directory(mapping_path, backup)
            try:
                _check_mapping_stamp(backup, previous)
            except BatchError:
                # The name changed between the check and the move. Return the
                # file just moved to its vacant name without overwriting a
                # concurrent writer. An interrupted recovery still requires
                # the original recorded stamp.
                moved = _stamp(backup)
                if moved is not None:
                    _publish_directory(backup, mapping_path)
                raise
        # An exclusive rename also works on filesystems without hard links.
        _publish_directory(mapping_temp, mapping_path)
    except (OSError, BatchError) as error:
        _withdraw_publication(destination, partial, identity, tree)
        if isinstance(error, FileExistsError):
            raise BatchError("save.mapping_conflict") from None
        raise


def _write_outputs(partial: Path, outputs: list[tuple[str, bytes]], should_cancel: Callable[[], bool] | None) -> None:
    for name, data in outputs:
        _check_cancel(should_cancel)
        write_private(partial / name, data)


def _check_publish_sources(preview: PreviewResult, should_cancel: Callable[[], bool] | None) -> None:
    if should_cancel is None:
        check_sources(preview)
    else:
        check_sources(preview, should_cancel=should_cancel)


def _prepare_mapping(stage: Path, path: Path, content: bytes, owned: list[tuple[Path, list[int] | None]]) -> Path:
    directory = make_partial_dir(stage, path)
    owned.append((directory, _identity(directory)))
    temporary = directory / "map-private.json"
    write_private(temporary, content)
    return temporary


def _check_mapping_stamp(path: Path, previous: list[int] | None) -> None:
    if not _matches_stamp(path, previous):
        raise BatchError("save.mapping_conflict")


def _remove_leftovers(owned: Iterable[tuple[Path, list[int] | None]]) -> None:
    failed = False
    for path, identity in owned:
        try:
            if identity is not None and _identity(path) == identity:
                _remove(path)
        except OSError:
            failed = True
    if failed:
        raise BatchError("save.cleanup_failed")
