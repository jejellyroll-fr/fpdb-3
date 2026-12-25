"""Request-scoped, bounded reads for Draw Research's existing hand reconstruction.

Only the known read queries used by Hand.select are buffered. Other queries are
sent to the original connection. The source Hand.select and its action identity
checks remain the authority for reconstruction.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from .database_queries import DatabaseQueriesMixin
from .loggingFpdb import get_logger

log = get_logger("research_draw_batch")
BATCH_SIZE = 128
MIN_BATCH_HANDS = 40

# Each predicate occurs once in the corresponding repository SQL template.
# The first expression is also the key projected into the buffered result.
_QUERIES = {
    "get_gameinfo_from_hid": ("h.id", r"\bh\.id\s*=\s*%s"),
    "playerHand": ("hp.handId", r"\bhp\.handId\s*=\s*%s"),
    "singleHand": ("h.id", r"\bid\s*=\s*%s"),
    "handActions": ("h.id", r"\bh\.id\s*=\s*%s"),
    "get_hands_showdown": ("hs.handId", r"\bhs\.handId\s*=\s*%s"),
    "get_hands_cashout": ("hc.handId", r"\bhc\.handId\s*=\s*%s"),
    "get_hands_splash": ("hp.handId", r"\bhp\.handId\s*=\s*%s"),
}
_HERO_SEAT = re.compile(r"\s*select\s+heroseat\s+from\s+Hands\s+where\s+id\s*=\s*(\d+)\s*", re.I)


def _normalized(sql: str) -> str:
    return " ".join(sql.casefold().split())


class _BatchCursor:
    def __init__(self, owner: _BatchDatabase):
        self.owner = owner
        self.description: Any = None
        self._rows: list[Any] = []
        self._offset = 0
        self._cursor: Any = None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        hero = _HERO_SEAT.fullmatch(sql)
        key = self.owner.query_keys.get(_normalized(sql))
        hand_id = int(hero.group(1)) if hero else (params[0] if len(params) == 1 else None)
        if hero:
            key = "hero_seat"
        if key and hand_id in self.owner.ordered_ids and key not in self.owner.disabled:
            try:
                description, rows = self.owner.rows_for(key, hand_id)
                self.description, self._rows, self._offset = description, rows, 0
                self._cursor = None
                return self
            except Exception as exc:  # noqa: BLE001 - fall back to the original query.
                self.owner.disabled.add(key)
                log.warning("Draw batch read unavailable for %s (%s); using individual reads", key, type(exc).__name__)
        self._cursor = self.owner.source.get_cursor()
        self._execute_original(sql, params, key)
        self.description = self._cursor.description
        return self

    def _execute_original(self, sql: str, params: Sequence[Any], key: str | None) -> None:
        # Optional legacy tables may be absent. PostgreSQL needs a savepoint
        # even for the individual fallback, whose caller may suppress errors.
        protect = getattr(self.owner.source, "backend", None) == 3 and key in {
            "get_hands_showdown", "get_hands_cashout", "get_hands_splash",
        }
        if not protect:
            # This is the unchanged repository query and its separately bound values.
            self._cursor.execute(sql, params)  # nosec B608  # nosemgrep
            return
        control = self.owner.source.get_cursor()
        try:
            control.execute("SAVEPOINT wave9_draw_fallback")
            try:
                # This is the unchanged repository query and its separately bound values.
                self._cursor.execute(sql, params)  # nosec B608  # nosemgrep
            except Exception:
                control.execute("ROLLBACK TO SAVEPOINT wave9_draw_fallback")
                raise
            finally:
                control.execute("RELEASE SAVEPOINT wave9_draw_fallback")
        finally:
            control.close()

    def fetchone(self) -> Any:
        if self._cursor is not None:
            return self._cursor.fetchone()
        if self._offset == len(self._rows):
            return None
        row = self._rows[self._offset]
        self._offset += 1
        return row

    def fetchall(self) -> Any:
        if self._cursor is not None:
            return self._cursor.fetchall()
        rows = self._rows[self._offset:]
        self._offset = len(self._rows)
        return rows


class _BatchConnection:
    def __init__(self, owner: _BatchDatabase):
        self.owner = owner

    def cursor(self) -> _BatchCursor:
        return _BatchCursor(self.owner)


class _BatchDatabase:
    # Reuse the application's decoding and legacy handling for these reads.
    get_gameinfo_from_hid = DatabaseQueriesMixin.get_gameinfo_from_hid
    get_hands_showdown = DatabaseQueriesMixin.get_hands_showdown
    get_hands_cashout = DatabaseQueriesMixin.get_hands_cashout
    get_hands_splash = DatabaseQueriesMixin.get_hands_splash

    def __init__(self, source: Any, hand_ids: Sequence[int]):
        self.source = source
        self.ordered_ids = tuple(hand_ids)
        self._gameinfo_cache: dict[int, Any] = {}
        self.connection = _BatchConnection(self)
        self.disabled: set[str] = set()
        self._buffers: dict[str, tuple[Any, dict[int, list[Any]]]] = {}
        self.query_keys = {_normalized(source.sql.query[key]): key for key in _QUERIES}

    def _rollback_after_failed_read(self) -> None:
        """Keep the caller's transaction intact on a missing splash column.

        Both PostgreSQL reads already recover to their own savepoints.
        A failed optional SELECT needs no connection rollback on SQLite or
        MySQL either. Never delegate the mixin's rollback to the source.
        """

    def __getattr__(self, name: str) -> Any:
        return getattr(self.source, name)

    def get_cursor(self, **_kwargs: Any) -> _BatchCursor:
        return _BatchCursor(self)

    def _query(self, key: str) -> str:
        placeholder = self.sql.query["placeholder"]
        if placeholder not in ("?", "%s"):
            raise ValueError("unrecognized SQL parameter marker")
        if key == "hero_seat":
            marks = ",".join([placeholder] * len(self.ordered_ids))
            return f"SELECT id, heroseat FROM Hands WHERE id IN ({marks})"  # nosec B608 - bound markers only
        column, predicate = _QUERIES[key]
        sql = self.sql.query[key]
        # Templates are finalized for the backend, so match their actual marker.
        marker = re.escape(placeholder)
        predicate = predicate.replace("%s", marker)
        marks = ",".join([placeholder] * len(self.ordered_ids))
        # Columns and templates come from repository SQL definitions. IDs remain bound parameters.
        sql, replacements = re.subn(predicate, f"{column} IN ({marks})", sql, count=1, flags=re.I)  # nosec B608
        if replacements != 1:
            raise ValueError("unrecognized hand read predicate")
        sql, replacements = re.subn(r"\bselect\b", f"SELECT {column} AS wave9_hand_id,", sql, count=1, flags=re.I)
        if replacements != 1:
            raise ValueError("unrecognized hand read projection")
        if key == "get_gameinfo_from_hid":
            sql = re.sub(r"\blimit\s+1\s*$", "", sql, flags=re.I)
        return sql

    def _read(self, key: str) -> tuple[Any, dict[int, list[Any]]]:
        sql = self._query(key)
        cursor = self.source.get_cursor()
        # PostgreSQL aborts a transaction on a failed statement. Protect the
        # optional batch read so the original single-hand fallback can run.
        savepoint = getattr(self.source, "backend", None) == 3
        if savepoint:
            cursor.execute("SAVEPOINT wave9_draw_batch")
        try:
            # Only repository templates and validated markers form SQL; IDs are bound.
            cursor.execute(sql, self.ordered_ids)  # nosec B608  # nosemgrep
            description = cursor.description[1:]
            grouped: dict[int, list[Any]] = defaultdict(list)
            for row in cursor.fetchall():
                grouped[int(row[0])].append(tuple(row[1:]))
            return description, grouped
        except Exception:
            if savepoint:
                cursor.execute("ROLLBACK TO SAVEPOINT wave9_draw_batch")
            raise
        finally:
            if savepoint:
                cursor.execute("RELEASE SAVEPOINT wave9_draw_batch")
            cursor.close()

    def rows_for(self, key: str, hand_id: int) -> tuple[Any, list[Any]]:
        if key not in self._buffers:
            self._buffers[key] = self._read(key)
        description, grouped = self._buffers[key]
        rows = grouped.get(hand_id, [])
        # The original game-info query has LIMIT 1 after the player join.
        return description, rows[:1] if key == "get_gameinfo_from_hid" else rows


class BatchHandLoader:
    """Keep at most one batch of raw rows for this Research request."""

    def __init__(self, db: Any, hand_ids: Sequence[int], batch_size: int = BATCH_SIZE):
        if batch_size < 1:
            raise ValueError("batch size must be positive")
        self.db = db
        self.ids = tuple(hand_ids)
        self.index = {hand_id: index for index, hand_id in enumerate(self.ids)}
        self.batch_size = batch_size
        self.batch_number: int | None = None
        self.batch: _BatchDatabase | None = None

    def __call__(self, hand_id: int) -> Any:
        from .Hand import hand_factory

        batch_number = self.index[hand_id] // self.batch_size
        if self.batch is None or self.batch_number != batch_number:
            start = batch_number * self.batch_size
            self.batch = _BatchDatabase(self.db, self.ids[start:start + self.batch_size])
            self.batch_number = batch_number
        return hand_factory(hand_id, self.db.config, self.batch)
