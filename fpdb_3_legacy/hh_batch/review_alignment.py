"""Private line indexes for bounded, aligned local source review."""

from __future__ import annotations

import os
import struct
from pathlib import Path

_ROW = struct.Struct(">QQQ")  # output byte offset, source byte offset, source line
_MAX_SOURCE_PAGE = 1024 * 1024


def _private_stream(path: Path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(path, flags, 0o600), "wb")


def publish(directory: Path, ordinal: int, source: str, output: str, removed: tuple[int, ...]) -> bool:
    """Write a private normalized source and index. No source text enters the report."""
    source_lines = source.splitlines()
    output_lines = output.splitlines(keepends=True)
    omitted = set(removed)
    if (
        len(omitted) != len(removed)
        or any(i < 0 or i >= len(source_lines) for i in omitted)
        or len(source_lines) - len(omitted) != len(output_lines)
    ):
        return False
    source_path, index_path = directory / f"{ordinal}.txt", directory / f"{ordinal}.idx"
    created = []
    try:
        directory.mkdir(mode=0o700, exist_ok=True)
        with _private_stream(source_path) as original:
            created.append(source_path)
            with _private_stream(index_path) as index:
                created.append(index_path)
                _write(original, index, source_lines, output_lines, omitted)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        return False
    return True


def _write(original, index, source_lines, output_lines, omitted):
    output_offset = source_offset = output_index = 0
    for line_number, line in enumerate(source_lines):
        if line_number not in omitted:
            index.write(_ROW.pack(output_offset, source_offset, line_number))
            output_offset += len(output_lines[output_index].encode("utf-8"))
            output_index += 1
        data = (line + "\n").encode("utf-8")
        original.write(data)
        source_offset += len(data)
    index.write(_ROW.pack(output_offset, source_offset, len(source_lines)))


def _find(index, offset: int) -> int:
    count = os.fstat(index.fileno()).st_size // _ROW.size
    low, high = 0, count
    while low < high:
        middle = (low + high) // 2
        index.seek(middle * _ROW.size)
        value, _, _ = _row(index)
        if value < offset:
            low = middle + 1
        else:
            high = middle
    if low == count:
        raise ValueError("offset outside index")
    index.seek(low * _ROW.size)
    if _row(index)[0] != offset:
        raise ValueError("offset is not a line boundary")
    return low


def _row(index):
    data = index.read(_ROW.size)
    if len(data) != _ROW.size:
        raise ValueError("incomplete index")
    return _ROW.unpack(data)


def _line_end(source, offset):
    source.seek(offset)
    line = source.readline(_MAX_SOURCE_PAGE + 1)
    if len(line) > _MAX_SOURCE_PAGE or not line.endswith(b"\n"):
        raise ValueError("source line too large or incomplete")
    return offset + len(line)


def _read(directory: Path, ordinal: int, start: int, end: int, *, hand_start: bool = False):
    with (directory / f"{ordinal}.idx").open("rb") as index, (directory / f"{ordinal}.txt").open("rb") as source:
        first, last = _find(index, start), _find(index, end)
        if last < first or last - first > end - start:
            raise ValueError("invalid range")
        previous_line = -1
        source_start = 0
        if first:
            index.seek((first - 1) * _ROW.size)
            _, previous_offset, previous_line = _row(index)
            source_start = _line_end(source, previous_offset)
        index.seek(first * _ROW.size)
        rows = [_row(index) for _ in range(last - first)]
        if hand_start and rows:
            # Exclude deletions belonging to the preceding hand.
            source_start = rows[0][1]
            previous_line = rows[0][2] - 1
        end_row = _row(index)
        # A following output line may have deleted lines before it. Leave those
        # for the next page, except at EOF where trailing deletions belong here.
        index.seek(0, os.SEEK_END)
        terminal = last == index.tell() // _ROW.size - 1
        if terminal:
            source_end = end_row[1]
        elif rows:
            source_end = _line_end(source, rows[-1][1])
        else:
            source_end = source_start
        if not 0 <= source_end - source_start <= _MAX_SOURCE_PAGE:
            raise ValueError("source page too large")
        source.seek(source_start)
        original = source.read(source_end - source_start).decode("utf-8")
    return rows, end_row, previous_line, terminal, original


def page(
    directory: Path, ordinal: int, start: int, end: int, masked: str, *, hand_start: bool = False
) -> tuple[str, str, list[int]]:
    """Read one output page and its source lines, inserting blank lines for deletions."""
    rows, end_row, previous_line, terminal, original = _read(directory, ordinal, start, end, hand_start=hand_start)
    lines = masked.splitlines(keepends=True)
    if len(lines) != len(rows):
        raise ValueError("page does not match index")
    aligned, insertions = [], []
    units = 0
    for line, (_, _, source_line) in zip(lines, rows, strict=True):
        missing = source_line - previous_line - 1
        if missing < 0:
            raise ValueError("invalid source order")
        if missing:
            aligned.append("\n" * missing)
            insertions.extend([units] * missing)
        aligned.append(line)
        units += len(line.encode("utf-16-le")) // 2
        previous_line = source_line
    if terminal:
        missing = end_row[2] - previous_line - 1
        if missing > 0:
            aligned.append("\n" * missing)
            insertions.extend([units] * missing)
    return "".join(aligned), original, insertions
