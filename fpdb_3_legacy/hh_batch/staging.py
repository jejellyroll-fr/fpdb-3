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
import hashlib
import json
import os
import secrets
import shutil
import stat
import sys
import tempfile
import time
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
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
_KINDS = ("names", "tokens", "hand", "tournament", "table", "time_shift")
_DEVELOPER_KINDS = ("names", "tokens")
_HERO_ALIAS = "hero"
_INPUTS = ".inputs.json"
_JOURNAL = ".partials"
_UNSAFE_CHARS = frozenset('<>:"/\\|?*')
_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))]
)


# -- locks ------------------------------------------------------------------

if sys.platform == "win32":
    import msvcrt

    def _lock(handle: int, *, blocking: bool) -> bool:
        while True:
            os.lseek(handle, 0, os.SEEK_SET)
            try:
                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
            except OSError:
                if not blocking:
                    return False
                time.sleep(0.05)
            else:
                return True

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
        removed = _purge(self.path)
        os.close(self._handle)
        self._handle = None
        if removed:
            with contextlib.suppress(OSError):
                lock_path(self.path).unlink()


def create_job() -> Job:
    """A new job directory; directories abandoned by dead processes are removed first."""
    root = staging_root()
    try:
        with _locked(root / ".guard"):
            _sweep(root)
            path = root / f"job-{secrets.token_hex(8)}"
            handle = os.open(lock_path(path), os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            _lock(handle, blocking=True)
            job = Job(path, handle)
            for directory in (job.path, job.stage, job.data, job.tmp):
                directory.mkdir(mode=0o700)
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
    except OSError:
        return True
    try:
        return _lock(handle, blocking=False)
    finally:
        os.close(handle)


def discard(job_dir: Path) -> None:
    """Remove an abandoned job: its directory, its partial copies and its lock."""
    if _purge(job_dir):
        with contextlib.suppress(OSError):
            lock_path(job_dir).unlink()


def _sweep(root: Path) -> int:
    removed = 0
    for name in {entry.name.removesuffix(".lock") for entry in root.glob("job-*")}:
        if abandoned(root / name):
            discard(root / name)
            removed += 1
    return removed


def _purge(job_dir: Path) -> bool:
    try:
        journaled = (job_dir / "stage" / _JOURNAL).read_text(encoding="utf-8")
    except (OSError, ValueError):
        journaled = ""
    left: list[Path] = []
    for line in journaled.splitlines():
        with contextlib.suppress(ValueError, TypeError):
            partial = Path(json.loads(line))
            if partial.name.startswith(PARTIAL_PREFIX):
                _remove(partial)
                if partial.exists():
                    left.append(partial)
    shutil.rmtree(job_dir, ignore_errors=True)
    if left:  # still open somewhere, on Windows: keep the note for the next sweep
        for directory in (job_dir, job_dir / "stage"):
            directory.mkdir(mode=0o700, exist_ok=True)
        for partial in dict.fromkeys(left):
            journal(job_dir / "stage", partial)
    return not job_dir.exists()


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):
            path.unlink()


def journal(stage: Path, partial: Path) -> None:
    """Note a temporary copy made outside the job, so a sweep can remove it."""
    descriptor = os.open(stage / _JOURNAL, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(str(partial)) + "\n")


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
        if _inside(target, staging_root()):
            raise BatchError("save.destination_unsafe")
    except PermissionError:
        raise BatchError("save.permission_denied") from None
    except (OSError, ValueError, RuntimeError):
        raise BatchError("save.destination_unavailable") from None
    return target


def check_sources(preview: PreviewResult) -> None:
    """Every source must still hold the bytes that were reviewed."""
    for item in preview.items:
        if item.status is not InputStatus.SUPPORTED:
            continue
        digest = hashlib.sha256()
        try:
            with item.path.open("rb") as handle:
                while block := handle.read(1 << 20):
                    digest.update(block)
        except OSError:
            raise BatchError("save.source_changed", file_ordinal=item.ordinal) from None
        if digest.hexdigest() != item.sha256:
            raise BatchError("save.source_changed", file_ordinal=item.ordinal)


def read_validated_outputs(preview: PreviewResult) -> list[tuple[str, bytes]]:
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
        if not safe_output_name(result.output_name):
            raise BatchError("save.unsafe_name", file_ordinal=result.ordinal)
        key = unicodedata.normalize("NFC", result.output_name).casefold()
        if key in taken:
            raise BatchError("save.name_collision", file_ordinal=result.ordinal)
        taken.add(key)
        staged = preview.staging_dir / "out" / result.output_name
        try:
            if not stat.S_ISREG(os.lstat(staged).st_mode):
                raise BatchError("save.staging_invalid", file_ordinal=result.ordinal)
            data = staged.read_bytes()
        except OSError:
            raise BatchError("save.staging_invalid", file_ordinal=result.ordinal) from None
        if hashlib.sha256(data).hexdigest() != preview.output_sha256.get(result.ordinal):
            raise BatchError("save.staging_changed", file_ordinal=result.ordinal)
        outputs.append((result.output_name, data))
    return outputs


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
    merged: dict[str, object] = {"format": MAPPING_FORMAT} if contributor else {}
    for kind in _KINDS if contributor else _DEVELOPER_KINDS:
        before, after = old.get(kind, {}), new.get(kind, {})
        if any(before.get(source, alias) != alias for source, alias in after.items()):
            raise BatchError("save.mapping_conflict")
        table = {**before, **after}
        if kind in _DEVELOPER_KINDS:
            # Two people never share an alias (one person may have two hero accounts).
            aliases = [alias.casefold() for alias in table.values() if alias.casefold() != _HERO_ALIAS]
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
        if _inside(path, REPO) or _inside(path, staging_root()):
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
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return partial


def _publish_directory(partial: Path, destination: Path) -> None:
    """Rename ``partial`` to ``destination``, which must not exist."""
    if os.name == "nt":
        os.rename(partial, destination)  # refuses any existing target
        return
    # POSIX rename would replace an empty folder someone just made: claim the
    # name first, then rename over our own claim.
    destination.mkdir(mode=0o700)
    try:
        os.rename(partial, destination)
    except OSError:
        destination.rmdir()
        raise


def publish_file(source: Path, destination: Path) -> None:
    """Give ``source`` the name ``destination``, which must not exist."""
    try:
        try:
            os.link(source, destination)
        except FileExistsError:
            raise
        except OSError:  # a filesystem without hard links
            os.close(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            try:
                os.replace(source, destination)
            except OSError:
                destination.unlink()
                raise
    except FileExistsError:
        raise BatchError("save.destination_exists") from None
    except PermissionError:
        raise BatchError("save.permission_denied") from None
    except OSError:
        raise BatchError("save.write_failed") from None


def commit(preview: PreviewResult, destination: Path) -> BatchReport:
    """Publish the reviewed batch at ``destination``, completely or not at all.

    The private mapping is written only when ``options.mapping_path`` asks for
    it; if it cannot be, the batch is withdrawn and the previous file is kept.
    """
    outputs = read_validated_outputs(preview)
    target = check_destination(preview, destination)
    if preview.options.mapping_path is None:
        _publish(preview, outputs, target, None, b"")
        return preview.report
    mapping_path = _mapping_target(preview, target)
    profile = preview.options.profile
    with _locked(staging_root() / ".mapping.lock"):
        content = _merged_mapping(load_mapping(mapping_path, profile), preview.mapping, profile)
        _publish(preview, outputs, target, mapping_path, content)
    return preview.report


def _publish(
    preview: PreviewResult,
    outputs: list[tuple[str, bytes]],
    destination: Path,
    mapping_path: Path | None,
    mapping: bytes,
) -> None:
    stage = preview.staging_dir
    assert stage is not None  # nosec B101
    partial: Path | None = None
    mapping_temp: Path | None = None
    failure = "save.write_failed"
    try:
        partial = make_partial_dir(stage, destination)
        for name, data in outputs:
            write_private(partial / name, data)
        if mapping_path is not None:
            failure = "save.mapping_failed"
            mapping_temp = mapping_path.parent / f"{PARTIAL_PREFIX}map-{secrets.token_hex(8)}"
            journal(stage, mapping_temp)
            write_private(mapping_temp, mapping)
            failure = "save.write_failed"
        check_sources(preview)
        _publish_directory(partial, destination)
        if mapping_path is not None:
            assert mapping_temp is not None  # nosec B101
            try:
                os.replace(mapping_temp, mapping_path)
            except BaseException:
                failure = "save.mapping_failed"
                _withdraw(destination, partial)
                raise
    except FileExistsError:
        raise BatchError("save.destination_exists") from None
    except PermissionError:
        raise BatchError("save.permission_denied" if failure == "save.write_failed" else failure) from None
    except OSError:
        raise BatchError(failure) from None
    finally:
        for leftover in (partial, mapping_temp):
            if leftover is not None:
                _remove(leftover)


def _withdraw(destination: Path, partial: Path) -> None:
    """Take back a batch this call has just published."""
    try:
        os.rename(destination, partial)
    except OSError:
        shutil.rmtree(destination, ignore_errors=True)
