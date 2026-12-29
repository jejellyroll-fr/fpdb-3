"""The real batch worker with a scripted engine and packager (#1626).

Run as ``python -m tests.helpers.hh_isolation_double <job directory>``: the
worker's own ``main`` does the silencing, serialisation and error reporting.
``HH_DOUBLE`` picks a behaviour, ``HH_BARRIER`` a folder the test and the
worker use to overlap on purpose.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import tempfile
import time
import types
import warnings
import zipfile
from pathlib import Path

from fpdb_3_legacy import hh_batch
from fpdb_3_legacy.hh_batch import contracts, worker

MARKER = "ZzSecretMarkerZz"
ALIASES = {"Alice": "p1", "Bob": "p2", "Charlie": "Hero", "David": "p3", "Emma": "p4"}


def _signal(name: str, value: object) -> None:
    folder = Path(os.environ["HH_BARRIER"])
    (folder / f"{name}.tmp").write_text(json.dumps(value), encoding="utf-8")
    os.replace(folder / f"{name}.tmp", folder / name)


def _wait_for(name: str) -> None:
    path = Path(os.environ["HH_BARRIER"]) / name
    deadline = time.monotonic() + 60
    while not path.exists():
        if time.monotonic() > deadline:
            raise TimeoutError(name)
        time.sleep(0.01)


def _parse_behind_a_barrier(path: Path) -> None:
    """Stop at the first seat the converter reports, until the test says go."""
    from fpdb_3_legacy import anonymize_hh
    from fpdb_3_legacy.Hand import Hand
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    original = Hand.addPlayer

    def converter(**kwargs):
        observe = kwargs["seat_observer"]
        held = []

        def holding(*args, **observed):
            if not held:
                held.append(True)
                _signal("collecting", Hand.addPlayer is original)
                _wait_for("go")
            return observe(*args, **observed)

        return PokerStars(**{**kwargs, "seat_observer": holding})

    with tempfile.TemporaryDirectory() as folder:
        parsed = anonymize_hh._parse(converter, anonymize_hh._temp_config(Path(folder)), path)
    _signal("seated", parsed.seated)
    _signal("unpatched", Hand.addPlayer is original)


def _leak(path: Path) -> None:
    """Everything a converter may do with private text."""
    from fpdb_3_legacy import anonymize_hh
    from fpdb_3_legacy.loggingFpdb import get_logger

    get_logger("hh_isolation_double").error(f"{MARKER} {path}")
    logging.getLogger().critical("%s", MARKER)
    warnings.warn(MARKER, stacklevel=1)
    print(MARKER)
    print(MARKER, file=sys.stderr)
    os.write(2, MARKER.encode())
    with tempfile.TemporaryDirectory() as folder:
        anonymizer = anonymize_hh.Anonymizer("PokerStars", anonymize_hh.Mapping(), Path(folder))
        anonymizer.collect(path, None)  # logs the raw hand, then raises with the file name


def _block(path: Path, progress, should_cancel) -> None:
    del path
    progress(contracts.Progress("scan", 0, 1))
    while not should_cancel():
        time.sleep(0.01)
    raise contracts.BatchError("inventory.cancelled")


def _hang(path: Path, progress, should_cancel) -> None:
    del path, should_cancel
    progress(contracts.Progress("scan", 0, 1))
    time.sleep(600)


def _error(path: Path, progress, should_cancel) -> None:
    raise contracts.BatchError("privacy.unknown_line", file_ordinal=0)


def _raise(error: type[BaseException], path: Path) -> None:
    raise error(f"{path}: {MARKER}")


def _leak_then_succeed(path: Path, progress, should_cancel) -> None:
    del progress, should_cancel
    try:
        _leak(path)
    except ValueError:
        pass


def _fail_after_collecting(path: Path, progress, should_cancel) -> None:
    """A converter that dies once it has reported seats, naming what it read."""
    del progress, should_cancel
    from fpdb_3_legacy import anonymize_hh
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    def converter(**kwargs):
        PokerStars(**kwargs)
        _signal("collected", True)
        raise RuntimeError(f"{path}: {MARKER}")

    with tempfile.TemporaryDirectory() as folder:
        anonymize_hh._parse(converter, anonymize_hh._temp_config(Path(folder)), path)


_BEHAVIOURS = {
    "block": _block,
    "hang": _hang,
    "error": _error,
    "crash": lambda *_: os._exit(9),
    "boom": lambda path, *_: _raise(ValueError, path),
    "exit": lambda path, *_: _raise(SystemExit, path),
    "leak": lambda path, *_: _leak(path),
    "leak-then-succeed": _leak_then_succeed,
    "parse": lambda path, *_: _parse_behind_a_barrier(path),
    "fail-after-collecting": _fail_after_collecting,
}


def _pseudonymise(path: Path, source: bytes) -> tuple[bytes, dict[str, str]]:
    del path
    text = source.decode("utf-8")
    seated = sorted(set(re.findall(r"^Seat \d+: (\w+) \(", text, re.MULTILINE)))
    names = {name: ALIASES.get(name, f"q{number}") for number, name in enumerate(seated)}
    for real, alias in names.items():
        text = text.replace(real, alias)
    return text.encode("utf-8"), names


def _fixture(path: Path, source: bytes) -> tuple[bytes, dict[str, str]]:
    """The developer fixture engine (#735) itself, inside the worker."""
    del source
    from fpdb_3_legacy import anonymize_hh

    folder = Path(tempfile.mkdtemp())
    anonymize_hh.run("Unibet", [path], folder / "out", folder / "map.json")
    names = json.loads((folder / "map.json").read_text(encoding="utf-8"))["names"]
    return (folder / "out" / path.name).read_bytes(), names


def _stage(ordinal: int, out: Path, data: bytes, should_cancel) -> None:
    mode = os.environ.get("HH_DOUBLE")
    target = out / f"hands_{ordinal}.txt"
    if mode == "write-barrier":  # killed, or released, with half a file on disk
        target.write_bytes(data[: len(data) // 2])
        _signal("writing", True)
        _wait_for("go")
    target.write_bytes(data)
    if mode == "cancel-while-staging":
        _signal("staged", True)
        while not should_cancel():
            time.sleep(0.01)
        raise contracts.BatchError("inventory.cancelled")


def build_preview(paths, options, staging_dir, *, progress=None, should_cancel=None):
    paths = [Path(path) for path in paths]
    behaviour = _BEHAVIOURS.get(os.environ.get("HH_DOUBLE", "ok"))
    if behaviour is not None:
        behaviour(paths[0], progress, should_cancel)
    transform = _fixture if os.environ.get("HH_DOUBLE") == "fixture" else _pseudonymise

    out = staging_dir / "out"
    out.mkdir(exist_ok=True)
    items, results, digests, mapping = [], [], {}, {}
    for ordinal, path in enumerate(paths):
        if ordinal and os.environ.get("HH_DOUBLE") == "late":  # output 0 is staged
            _raise(ValueError, path)
        source = path.read_bytes()
        items.append(
            contracts.SourceItem(
                ordinal,
                path,
                contracts.InputStatus.SUPPORTED,
                room="PokerStars",
                sha256=hashlib.sha256(source).hexdigest(),
                size=len(source),
            )
        )
        data, names = transform(path, source)
        mapping.update(names)
        _stage(ordinal, out, data, should_cancel)
        digests[ordinal] = hashlib.sha256(data).hexdigest()
        name = f"hands_{ordinal}.txt"
        results.append(contracts.FileResult(ordinal, contracts.FileState.VALIDATED, name, hands=1))
        progress(contracts.Progress("transform", ordinal + 1, len(paths), ordinal))
    return contracts.PreviewResult(
        report=contracts.BatchReport(options.profile, tuple(results)),
        items=tuple(items),
        staging_dir=staging_dir,
        mapping={"names": mapping},
        options=options,
        hero="Charlie",
        output_sha256=digests,
        hands=tuple(contracts.HandEntry(ordinal, 0, "studhi") for ordinal in range(len(paths))),
    )


def build_package(preview, selections, destination_zip, *, descriptors=None, progress=None, should_cancel=None):
    del descriptors, should_cancel
    if os.environ.get("HH_DOUBLE_PACKAGE") == "hang":
        destination_zip.write_bytes(b"PK half an archive")
        progress(contracts.Progress("save", 0, 1))
        time.sleep(600)
    names = tuple(result.output_name for result in preview.report.files)
    with zipfile.ZipFile(destination_zip, "x") as archive:
        for name in names:
            archive.write(preview.staging_dir / "out" / name, name)
    with destination_zip.open("rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
    return contracts.PackageResult(destination_zip, names, offer_text=f"{len(selections)} selection(s)",
                                   archive_sha256=digest)


def main() -> int:
    for name, function in (("engine", build_preview), ("package", build_package)):
        module = types.ModuleType(f"fpdb_3_legacy.hh_batch.{name}")
        setattr(module, function.__name__, function)
        sys.modules[module.__name__] = module  # pylint: disable=no-member
        setattr(hh_batch, name, module)
    return worker.main()


if __name__ == "__main__":
    raise SystemExit(main())
