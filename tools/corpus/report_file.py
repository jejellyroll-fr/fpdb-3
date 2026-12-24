"""Corpus reports and checkpoints on disk, read and written one case at a time (#1534).

A report is one JSON document with one case per line, a checkpoint one JSON value per
line. Both are read by streaming their lines, so their size does not matter. A report
laid out any other way, by hand or by another tool, is still read, but whole.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

from tools.corpus import fetch

#: Line-delimited checkpoint format written incrementally to the --output file
#: while a run is in flight, so an interrupted run leaves a resumable partial.
CHECKPOINT_FORMAT = "fpdb-corpus-checkpoint"
_CASES = '  "cases": ['
#: Characters copied at a time: the default is 16 times this on Windows, held several times over.
_COPY_SIZE = 64 * 1024


# -- writing ----------------------------------------------------------------------------


def _head_text(report: Mapping[str, Any]) -> str:
    return "{\n" + "".join(
        f"  {json.dumps(key)}: {json.dumps(report[key], sort_keys=True, ensure_ascii=False)},\n"
        for key in sorted(report)
        if key != "cases"
    )


def _cases_text(cases: Iterable[Mapping[str, Any]]) -> Iterator[str]:
    lead = f"{_CASES}\n"
    for record in cases:
        yield f"{lead}    {json.dumps(record, sort_keys=True, ensure_ascii=False)}"
        lead = ",\n"
    yield "\n  ]\n}\n" if lead == ",\n" else f"{_CASES}]\n}}\n"


def dumps(report: Mapping[str, Any]) -> str:
    """The report as JSON with one case per line: stable bytes, readable diffs."""
    return _head_text(report) + "".join(_cases_text(report.get("cases", [])))


def write_report(path: Path, report: Mapping[str, Any], metrics: Callable[[], Mapping[str, Any]]) -> None:
    """Write the report, with the *metrics* taken once its cases are serialized.

    The header comes first in the file but the metrics are known last, so the cases are
    written aside. An existing file is replaced in one step at the end: it is the run's
    checkpoint, which a failed write must not destroy.
    """
    with tempfile.TemporaryFile("w+", encoding="utf-8", newline="\n") as body:
        body.writelines(_cases_text(report["cases"]))
        head = _head_text({**report, "metrics": metrics()})
        body.seek(0)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            mode = path.stat().st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None and not stat.S_ISREG(mode):
            # /dev/stdout, a pipe: nothing to replace. Opened by its own name, as Linux
            # resolves a pipe's to one that does not exist.
            with path.open("w", encoding="utf-8") as handle:
                handle.write(head)
                shutil.copyfileobj(body, handle, _COPY_SIZE)
            return
        target = path.resolve()  # through a symbolic link, never in its place
        partial = target.with_name(f".{target.name}.{secrets.token_hex(8)}.partial")
        # "x" refuses a name that is taken, a link planted in a shared directory included.
        # Opened before the try: a file that is not ours is not cleaned up either.
        output = partial.open("x", encoding="utf-8")
        try:
            with output:
                if mode is not None:
                    partial.chmod(stat.S_IMODE(mode))
                output.write(head)
                shutil.copyfileobj(body, output, _COPY_SIZE)
            partial.replace(target)
        except BaseException:
            with contextlib.suppress(OSError):
                partial.unlink(missing_ok=True)
            raise


# -- reading ----------------------------------------------------------------------------


class StoredRecords:
    """The case records of a file, read from it again on every iteration.

    They hold only as long as the file does: copy them before overwriting it.
    """

    def __init__(self, read: Callable[[], Iterator[Mapping[str, Any]]], count: int) -> None:
        self._read = read
        self._count = count

    def __len__(self) -> int:
        return self._count

    def __iter__(self) -> Iterator[Mapping[str, Any]]:
        return self._read()


def _report_rows(path: Path, offset: int) -> Iterator[Any]:
    """The case lines of a report from *offset*; ValueError when the layout is another one."""
    with path.open("rb") as handle:
        handle.seek(offset)
        more = True
        for line in handle:
            text = line.decode("utf-8").rstrip("\r\n")
            if text == "  ]":
                if more or handle.read().split() != [b"}"]:
                    break
                return
            if not more:
                break
            more = text.endswith(",")
            yield json.loads(text[:-1] if more else text)
    raise ValueError("not a report with one case per line")


def _streamed_report(path: Path) -> dict[str, Any] | None:
    """The report with its cases left on disk, or None when it is not laid out as :func:`dumps` does."""
    with path.open("rb") as handle:
        if handle.readline().strip() != b"{":
            return None
        head: list[str] = []
        for line in handle:
            text = line.decode("utf-8").rstrip("\r\n")
            if text == _CASES:
                break
            head.append(text)
        else:
            return None
        offset = handle.tell()
    try:
        report = json.loads("{" + "".join(head).removesuffix(",") + "}")
        # Every line is checked now: a damaged report is refused before a run, not after it.
        count = sum(1 for _ in _report_rows(path, offset))
    except ValueError:
        return None
    return {**report, "cases": StoredRecords(lambda: _report_rows(path, offset), count)}


def read_report(path: Path) -> Any:
    """The JSON document of a report file, its cases streamed when its layout allows it."""
    streamed = _streamed_report(path)
    return json.loads(path.read_text(encoding="utf-8")) if streamed is None else streamed


def first_line(path: Path) -> str:
    """The first line of a file that is not blank, or an empty text."""
    with path.open(encoding="utf-8") as handle:
        return next((line for line in handle if line.strip()), "")


def is_checkpoint(line: str) -> bool:
    """Whether a file that starts with this line is an incremental checkpoint."""
    try:
        header = json.loads(line)
    except json.JSONDecodeError:
        return False
    return isinstance(header, dict) and header.get("format") == CHECKPOINT_FORMAT


def _checkpoint_items(path: Path) -> Iterator[Any]:
    """Every line of a checkpoint after its header.

    A crash can tear only the line being written, so a final line that does not
    parse is dropped; a torn line anywhere else is corruption and refused.
    """
    with path.open("rb") as handle:
        lines = ((number, line) for number, line in enumerate(handle, start=1) if line.strip())
        next(lines, None)
        for number, line in lines:
            try:
                item = json.loads(line.decode("utf-8"))
            except ValueError as exc:
                if next(lines, None) is None:
                    return
                raise fetch.CorpusError(f"{path} checkpoint line {number} is not a case record: {exc}") from exc
            yield item


def _done_marker(item: Any) -> tuple[str, str] | None:
    if isinstance(item, dict) and isinstance(item.get("done"), str) and isinstance(item.get("file"), str):
        return item["done"], item["file"]
    return None


def read_checkpoint(path: Path) -> tuple[StoredRecords, frozenset[tuple[str, str]]]:
    """The case records, left on disk, and the done markers of an incremental checkpoint."""
    markers: set[tuple[str, str]] = set()
    count = 0
    for item in _checkpoint_items(path):
        marker = _done_marker(item)
        if marker is None:
            count += 1
        else:
            markers.add(marker)

    def records() -> Iterator[Mapping[str, Any]]:
        return (item for item in _checkpoint_items(path) if _done_marker(item) is None)

    return StoredRecords(records, count), frozenset(markers)
