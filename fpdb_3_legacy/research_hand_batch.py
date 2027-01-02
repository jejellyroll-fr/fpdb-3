"""Request-scoped, bounded reads for Research's existing hand reconstruction.

Only the known read queries used by Hand.select are buffered. Other queries are
sent to the original connection. The source Hand.select and its action identity
checks remain the authority for reconstruction.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import Any, cast

from .database_queries import DatabaseQueriesMixin
from .loggingFpdb import get_logger
from .research_batch_sql import batch_read_sql

log = get_logger("research_hand_batch")
BATCH_SIZE = 128
MIN_BATCH_HANDS = 40
MAX_READ_IDS = 900


class _BatchCursor:
    def __init__(self, owner: _BatchDatabase):
        self.owner = owner
        self.description: Any = None
        self._rows: list[Any] = []
        self._offset = 0
        self._cursor: Any = None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        # Match both database placeholder styles used by the provenance loader.
        provenance_queries = (
            "SELECT sourceProvenance, sourceResolved FROM Hands WHERE id=?",
            "SELECT sourceProvenance, sourceResolved FROM Hands WHERE id=%s",
        )
        key = "handProvenance" if sql in provenance_queries else None
        return self.execute_hand_read(key, sql, params)

    def execute_hand_read(self, key: str | None, sql: str, params: Sequence[Any]) -> Any:
        hand_id = params[0] if len(params) == 1 else None
        if key and hand_id in self.owner.ordered_ids and key not in self.owner.disabled:
            try:
                description, rows = self.owner.rows_for(key, hand_id)
                self.description, self._rows, self._offset = description, rows, 0
                self._cursor = None
                return self
            except Exception as exc:  # noqa: BLE001 - fall back to the original query.
                self.owner.disabled.add(key)
                self.owner.failure_reasons[key] = type(exc).__name__
                log.warning("Research batch read unavailable for %s (%s); using individual reads", key, type(exc).__name__)
        if key in self.owner.disabled:
            self.owner.fallback_counts[(key, self.owner.failure_reasons.get(key, "disabled"))] += 1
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

    def close(self) -> None:
        cursor, self._cursor = self._cursor, None
        self._rows = []
        self._offset = 0
        self.description = None
        if cursor is not None:
            cursor.close()


class _BatchConnection:
    def __init__(self, owner: _BatchDatabase):
        self.owner = owner

    def cursor(self) -> _BatchCursor:
        return _BatchCursor(self.owner)


class _BatchDatabase:  # pylint: disable=too-many-instance-attributes
    # Reuse the application's decoding and legacy handling for these reads.
    get_hands_showdown = DatabaseQueriesMixin.get_hands_showdown
    get_hands_cashout = DatabaseQueriesMixin.get_hands_cashout
    get_hands_splash = DatabaseQueriesMixin.get_hands_splash

    def get_gameinfo_from_hid(self, hand_id: int) -> Any:
        # The mixin only uses the connection, SQL and cache provided by this adapter.
        return DatabaseQueriesMixin.get_gameinfo_from_hid(cast(DatabaseQueriesMixin, self), hand_id)

    def __init__(self, source: Any, hand_ids: Sequence[int]):
        self.source = source
        self.ordered_ids = tuple(dict.fromkeys(hand_ids))
        self._gameinfo_cache: dict[int, Any] = {}
        self.connection = _BatchConnection(self)
        self.disabled: set[str] = set()
        self.failure_reasons: dict[str, str] = {}
        self.fallback_counts: Counter[tuple[str, str]] = Counter()
        self.read_counts: Counter[str] = Counter()
        self._buffers: dict[str, tuple[Any, dict[int, list[Any]]]] = {}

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
        return batch_read_sql(key, self.sql.query["placeholder"], len(self.ordered_ids))

    def _read(self, key: str) -> tuple[Any, dict[int, list[Any]]]:
        limit = MAX_READ_IDS
        connection = getattr(self.source, "connection", None) or getattr(self.source, "_connection", None)
        if getlimit := getattr(connection, "getlimit", None):
            import sqlite3

            limit = min(limit, getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER))
        if limit < 1:
            raise ValueError("Database does not permit bound parameters")
        grouped: dict[int, list[Any]] = defaultdict(list)
        description = None
        for start in range(0, len(self.ordered_ids), limit):
            ids = self.ordered_ids[start:start + limit]
            sql = self._query(key) if len(ids) == len(self.ordered_ids) else batch_read_sql(
                key, self.sql.query["placeholder"], len(ids)
            )
            self.read_counts[key] += 1
            columns, rows = self._read_lot(sql, ids)
            if description is None:
                description = columns
            for hand_id, values in rows.items():
                grouped[hand_id].extend(values)
        return description, grouped

    def _read_lot(self, sql: str, ids: Sequence[int]) -> tuple[Any, dict[int, list[Any]]]:
        cursor = self.source.get_cursor()
        # PostgreSQL aborts a transaction on a failed statement. Protect the
        # optional batch read so the original single-hand fallback can run.
        savepoint = getattr(self.source, "backend", None) == 3
        if savepoint:
            cursor.execute("SAVEPOINT wave9_draw_batch")
        try:
            # Only repository templates and validated markers form SQL; IDs are bound.
            cursor.execute(sql, ids)  # nosec B608  # nosemgrep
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


class BatchHandLoader:  # pylint: disable=too-many-instance-attributes
    """Keep at most one batch of raw rows for this Research request."""

    def __init__(
        self, db: Any, hand_ids: Sequence[int], batch_size: int = BATCH_SIZE, *,
        allowed_variants: frozenset[str] | None = None, required_limit_type: str | None = None,
        required_game_type: str | None = None, required_table_size: int | None = None,
    ):
        if batch_size < 1:
            raise ValueError("batch size must be positive")
        self.db = db
        self.ids = tuple(hand_ids)
        self.index = {hand_id: index for index, hand_id in enumerate(self.ids)}
        self.batch_size = batch_size
        self.allowed_variants = allowed_variants
        self.required_limit_type = required_limit_type
        self.required_game_type = required_game_type
        self.required_table_size = required_table_size
        self.batch_number: int | None = None
        self.batch: _BatchDatabase | None = None
        self._completed_fallbacks: Counter[tuple[str, str]] = Counter()
        self._family_fallbacks: Counter[tuple[str, str]] = Counter()
        self._completed_reads: Counter[str] = Counter()
        self._scope_error: str | None = None

    @property
    def read_counts(self) -> Counter[str]:
        """Number of attempted batch SQL reads by operation."""
        counts = self._completed_reads.copy()
        if self.batch is not None:
            counts.update(self.batch.read_counts)
        return counts

    @property
    def fallback_counts(self) -> Counter[tuple[str, str]]:
        """Counts by operation and exception type, without SQL or hand data."""
        counts = self._completed_fallbacks + self._family_fallbacks
        if self.batch is not None:
            counts.update(self.batch.fallback_counts)
        return counts

    def _family_reason(self, hand_id: int) -> str | None:
        if self.batch is None or self.allowed_variants is None:
            raise RuntimeError("Batch family check requires a configured batch")
        info = self.batch.get_gameinfo_from_hid(hand_id) or {}
        if str(info.get("category") or "").lower() not in self.allowed_variants:
            return "unsupported_variant"
        if self.required_limit_type and info.get("limitType") != self.required_limit_type:
            return "unsupported_limit"
        if self.required_game_type and info.get("type") != self.required_game_type:
            return "unsupported_format"
        if self.required_table_size is None or self._scope_error:
            return self._scope_error
        try:
            _, rows = self.batch.rows_for("table_size", hand_id)
        except Exception as exc:  # noqa: BLE001 - individual fallback preserves the source path.
            self._scope_error = f"scope_read_{type(exc).__name__}"
            return self._scope_error
        return None if rows and rows[0][0] == self.required_table_size else "unsupported_table_size"

    def __call__(self, hand_id: int) -> Any:
        from .Hand import hand_factory

        batch_number = self.index[hand_id] // self.batch_size
        if self.batch is None or self.batch_number != batch_number:
            if self.batch is not None:
                self._completed_fallbacks.update(self.batch.fallback_counts)
                self._completed_reads.update(self.batch.read_counts)
            start = batch_number * self.batch_size
            self.batch = _BatchDatabase(self.db, self.ids[start:start + self.batch_size])
            self.batch_number = batch_number
            self._scope_error = None
        if self.allowed_variants is not None and (reason := self._family_reason(hand_id)):
            self._family_fallbacks[("family", reason)] += 1
            return hand_factory(hand_id, self.db.config, self.db)
        return hand_factory(hand_id, self.db.config, self.batch)
