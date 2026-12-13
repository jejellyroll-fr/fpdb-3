"""The thread that writes a HUD bookmark with a connection of its own (#975).

One short-lived thread per click: it opens its own :class:`Database`, so the
write never shares the importer's, the HUD read worker's or the Qt thread's
connection, runs :func:`hud_hand_bookmark.mark_target`, and closes the
connection. The Qt thread only starts it and receives the outcome by signal.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

from fpdb_3_legacy import Database
from fpdb_3_legacy.hud_hand_bookmark import (
    BookmarkResult,
    HudBookmarkOutcome,
    HudBookmarkTarget,
    mark_target,
)
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("hud")

# Workers still running. The table menu that started one may be closed before it
# ends, and a QThread destroyed while running aborts the process.
_RUNNING: set[HudBookmarkWorker] = set()


class HudBookmarkWorker(QThread):
    """Bookmark one captured hand off the Qt thread."""

    outcome = Signal(object)

    def __init__(
        self,
        config: Any,
        target: HudBookmarkTarget,
        parent: QObject | None = None,
        db_factory: Callable[..., Any] = Database.Database,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.target = target
        self.db_factory = db_factory

    def run(self) -> None:
        """Connect, mark, and always report an outcome."""
        database = None
        try:
            database = self.db_factory(self.config)
            result = mark_target(database, self.target)
        except Exception as exc:  # intentional broad catch: the click must always get an answer
            log.exception("HUD bookmark worker could not reach the database")
            result = HudBookmarkOutcome(BookmarkResult.FAILED, self.target.table_key, self.target.hand_id, str(exc))
        finally:
            if database is not None:
                with contextlib.suppress(Exception):
                    database.close_connection()
        self.outcome.emit(result)


def start_bookmark(
    config: Any,
    target: HudBookmarkTarget,
    on_outcome: Callable[[HudBookmarkOutcome], None],
    db_factory: Callable[..., Any] = Database.Database,
) -> HudBookmarkWorker:
    """Start the write; ``on_outcome`` runs on the caller's thread when it ends."""
    worker = HudBookmarkWorker(config, target, db_factory=db_factory)
    _RUNNING.add(worker)
    worker.outcome.connect(on_outcome)
    worker.finished.connect(lambda: _RUNNING.discard(worker))
    worker.finished.connect(worker.deleteLater)
    worker.start()
    return worker


def wait_for_bookmarks(timeout_ms: int = 5000) -> bool:
    """Wait for the writes still running; True when none is left within ``timeout_ms``.

    The HUD calls it as it shuts down: a write that waits on a database lock must not
    be cut off before it commits, nor its thread destroyed while it runs.
    """
    deadline = time.monotonic() + timeout_ms / 1000
    for worker in list(_RUNNING):
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        try:
            if not worker.wait(remaining):
                log.warning("A HUD bookmark was still being written when the HUD stopped")
                return False
        except RuntimeError:  # the thread object is already gone: it has finished
            continue
    return True
