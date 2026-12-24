"""A borrowed database connection for research workers, Qt free (#366).

The research panes all run their queries off the Qt event loop, and a thread
must not share the widget's cursor. This is the one place that says how a
worker gets its own connection, so a second pane needing one does not have to
copy a context manager out of a GUI module.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any


class WorkerDatabase:
    """Small read-only Database facade around a borrowed DB-API connection."""

    def __init__(self, owner: Any, connection: Any) -> None:
        self.backend = owner.backend
        self.sql = owner.sql
        self.config = getattr(owner, "config", None)
        self._connection = connection

    def get_cursor(self) -> Any:
        return self._connection.cursor()

    def get_gameinfo_from_hid(self, hand_id: Any) -> Any:
        """Read the hand factory's game identity on this worker connection."""
        query = self.sql.query["get_gameinfo_from_hid"].replace("%s", self.sql.query["placeholder"])
        cursor = self._connection.cursor()
        cursor.execute(query, (hand_id,))
        row = cursor.fetchone()
        if row is None:
            return None
        keys = (
            "sitename", "category", "base", "type", "limitType", "hilo", "sb", "bb",
            "sbet", "bbet", "currency", "gametypeId", "split",
        )
        return dict(zip(keys, row, strict=False))


@contextlib.contextmanager
def worker_database(db: Any) -> Iterator[Any]:
    """Give research workers a dedicated connection when the DB supports it."""
    acquire = getattr(db, "worker_connection", None)
    if callable(acquire):
        with acquire() as connection:
            yield WorkerDatabase(db, connection)
    else:
        # Lightweight test doubles and legacy adapters may not expose the pool.
        yield db


__all__ = ["WorkerDatabase", "worker_database"]
