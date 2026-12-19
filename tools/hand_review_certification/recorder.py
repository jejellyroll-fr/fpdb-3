"""Statement, row-count, and phase timing recorder for certification runs (#976)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

_WHITESPACE = re.compile(r"\s+")


def normalize_sql(sql: str) -> str:
    """Collapse whitespace so equivalent statements aggregate across revisions."""
    return _WHITESPACE.sub(" ", str(sql)).strip()


def statement_label(sql: str) -> str:
    """Return a stable, readable label without bind values or private data."""
    normalized = normalize_sql(sql).lower()
    if "case when b.note" in normalized:
        return "bookmark_annotations_in_range"
    if "from handbookmarks" in normalized or "into handbookmarks" in normalized or "update handbookmarks" in normalized:
        return "bookmark_" + normalized.split(" ", 1)[0]
    if "handbookmark_tags" in normalized:
        return "bookmark_tags_" + normalized.split(" ", 1)[0]
    if "from handtags" in normalized or "into handtags" in normalized or "update handtags" in normalized:
        return "tags_" + normalized.split(" ", 1)[0]
    if "handviewersortrows" in normalized:
        return "hand_viewer_sort_rows"
    normalized = re.sub(r"(=\s*)\d+", r"\1?", normalized)
    label = normalized if len(normalized) <= 100 else normalized[:97] + "..."
    return label


@dataclass
class Statement:  # pylint: disable=too-many-instance-attributes  # one driver call and its fetch record
    """One driver call and the rows its caller fetched."""

    phase: str
    label: str
    sql: str
    parameter_count: int
    execute_ms: float = 0.0
    fetch_ms: float = 0.0
    rows: int = 0
    error: str = ""


@dataclass
class Scope:
    """Wall time and statements attributed to one named phase."""

    name: str
    wall_ms: float
    statements: int
    rows: int


@dataclass
class QueryRecorder:
    """Collect raw statement evidence and nested wall-clock scopes."""

    statements: list[Statement] = field(default_factory=list)
    scopes: list[Scope] = field(default_factory=list)
    _phases: list[str] = field(default_factory=list)
    _starts: list[tuple[str, float, int, int]] = field(default_factory=list)

    @property
    def phase(self) -> str:
        return self._phases[-1] if self._phases else "unscoped"

    def reset(self) -> None:
        self.statements.clear()
        self.scopes.clear()
        self._phases.clear()
        self._starts.clear()

    @contextmanager
    def scope(self, name: str) -> Iterator[None]:
        """Attribute statements to the innermost scope and record its wall time."""
        self._phases.append(name)
        self._starts.append((name, perf_counter(), len(self.statements), self.rows))
        try:
            yield
        finally:
            phase, started, statement_start, row_start = self._starts.pop()
            self._phases.pop()
            self.scopes.append(
                Scope(
                    name=phase,
                    wall_ms=(perf_counter() - started) * 1000,
                    statements=len(self.statements) - statement_start,
                    rows=self.rows - row_start,
                ),
            )

    @property
    def rows(self) -> int:
        return sum(statement.rows for statement in self.statements)

    def started(self, sql: str, parameters: Any) -> Statement:
        try:
            parameter_count = len(parameters)
        except TypeError:
            parameter_count = 0
        statement = Statement(
            phase=self.phase,
            label=statement_label(sql),
            sql=normalize_sql(sql),
            parameter_count=parameter_count,
        )
        self.statements.append(statement)
        return statement

    def summary(self) -> dict[str, Any]:
        """Aggregate the raw records without discarding the raw statement list."""
        by_phase: dict[str, dict[str, Any]] = {}
        by_label: dict[str, dict[str, Any]] = {}
        for statement in self.statements:
            for target, key in ((by_phase, statement.phase), (by_label, statement.label)):
                aggregate = target.setdefault(key, {"statements": 0, "rows": 0, "execute_ms": 0.0, "fetch_ms": 0.0})
                aggregate["statements"] += 1
                aggregate["rows"] += statement.rows
                aggregate["execute_ms"] += statement.execute_ms
                aggregate["fetch_ms"] += statement.fetch_ms
        return {
            "statements": len(self.statements),
            "rows": self.rows,
            "execute_ms": sum(statement.execute_ms for statement in self.statements),
            "fetch_ms": sum(statement.fetch_ms for statement in self.statements),
            "by_phase": by_phase,
            "by_label": by_label,
            "scopes": [scope.__dict__ for scope in self.scopes],
        }


class CursorRecorder:
    """Delegate a driver cursor while recording execute and fetch evidence."""

    def __init__(self, cursor: Any, recorder: QueryRecorder) -> None:
        object.__setattr__(self, "_cursor", cursor)
        object.__setattr__(self, "_recorder", recorder)
        object.__setattr__(self, "_last", None)

    def execute(self, sql: str, parameters: Any = ()) -> CursorRecorder:
        statement = self._recorder.started(sql, parameters)
        object.__setattr__(self, "_last", statement)
        started = perf_counter()
        try:
            self._cursor.execute(sql, parameters)
        except Exception as error:
            statement.error = type(error).__name__
            raise
        finally:
            statement.execute_ms = (perf_counter() - started) * 1000
        return self

    def executemany(self, sql: str, parameters: Any) -> CursorRecorder:
        statement = self._recorder.started(sql, parameters)
        object.__setattr__(self, "_last", statement)
        started = perf_counter()
        try:
            self._cursor.executemany(sql, parameters)
            statement.rows = max(0, int(self._cursor.rowcount))
        except Exception as error:
            statement.error = type(error).__name__
            raise
        finally:
            statement.execute_ms = (perf_counter() - started) * 1000
        return self

    def _fetched(self, rows: Any, started: float, count: int) -> Any:
        statement = self._last
        if statement is not None:
            statement.fetch_ms += (perf_counter() - started) * 1000
            statement.rows += count
        return rows

    def fetchall(self) -> Any:
        started = perf_counter()
        rows = self._cursor.fetchall()
        return self._fetched(rows, started, len(rows))

    def fetchone(self) -> Any:
        started = perf_counter()
        row = self._cursor.fetchone()
        return self._fetched(row, started, int(row is not None))

    def fetchmany(self, size: int | None = None) -> Any:
        started = perf_counter()
        rows = self._cursor.fetchmany() if size is None else self._cursor.fetchmany(size)
        return self._fetched(rows, started, len(rows))

    def __iter__(self) -> Iterator[Any]:
        iterator = iter(self._cursor)
        while True:
            started = perf_counter()
            try:
                row = next(iterator)
            except StopIteration:
                return
            yield self._fetched(row, started, 1)

    def __enter__(self) -> CursorRecorder:
        self._cursor.__enter__()
        return self

    def __exit__(self, *exc_info: Any) -> Any:
        return self._cursor.__exit__(*exc_info)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._cursor, name, value)


class ConnectionRecorder:
    """Delegate a DB-API connection and wrap every cursor it supplies."""

    def __init__(self, connection: Any, recorder: QueryRecorder) -> None:
        object.__setattr__(self, "_connection", connection)
        object.__setattr__(self, "_recorder", recorder)

    def cursor(self, *args: Any, **kwargs: Any) -> CursorRecorder:
        return CursorRecorder(self._connection.cursor(*args, **kwargs), self._recorder)

    def __enter__(self) -> ConnectionRecorder:
        self._connection.__enter__()
        return self

    def __exit__(self, *exc_info: Any) -> Any:
        return self._connection.__exit__(*exc_info)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._connection, name, value)


def attach(database: Any) -> QueryRecorder:
    """Wrap an open legacy ``Database`` connection and return its recorder."""
    recorder = QueryRecorder()
    connection = ConnectionRecorder(database.connection, recorder)
    database.connection = connection
    if getattr(database, "cursor", None) is not None:
        database.cursor = CursorRecorder(database.cursor, recorder)
    return recorder
