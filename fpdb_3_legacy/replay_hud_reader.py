"""Reading the replay HUD's statistics off the UI thread.

One hand needs one read: the HUD's own aggregate over the hands played before it
(:mod:`fpdb_3_legacy.replay_hud_stats`), the table values, and the profile's
analytics cells. That is seconds of database time on a long history, so
:class:`ReplayHudWorker` runs it in its own thread on its own connection, and the
Qt side only ever sees a finished :class:`ReplayHudAnswer`.

:class:`ReplayHudService` numbers the reads: an answer about a hand or a profile
that has been left behind is dropped, never shown. Stepping through a hand reads
nothing -- every frame of it has the same past -- and going back to a hand just
seen finds its answer still there.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from queue import Empty, Queue
from typing import Any, Final

from PySide6.QtCore import QObject, QThread, Signal

from fpdb_3_legacy import Database, session_guard
from fpdb_3_legacy.analytics_query import Cutoff, Query
from fpdb_3_legacy.hud_analytics_stats import AnalyticsStatProvider, bindings_from_config
from fpdb_3_legacy.hud_read_service import mark_players_with_notes
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_hud_stats import ReplayHudQuestion, stats_before_hand, table_stats_before_hand

log = get_logger("replay_hud")

#: How long the worker waits between attempts to open its connection.
DB_RETRY_SECONDS = 5.0
#: How long an idle worker blocks on its queue before checking whether it should stop.
QUEUE_POLL_SECONDS = 0.2
#: How many answers are kept, so moving back and forth between hands reads once.
ANSWERS_KEPT = 16

HUD_LOADING: Final = "loading"
HUD_READY: Final = "ready"
HUD_ERROR: Final = "error"


@dataclass(frozen=True)
class ReplayHudRequest:
    """One read: the statistics asked for, and the profile they are shown in.

    ``generation`` is the service's number for it, carried through to the answer
    so one that comes back too late can be told apart.
    """

    generation: int
    question: ReplayHudQuestion
    profile: str = ""
    site: str = ""


@dataclass(frozen=True)
class ReplayHudAnswer:
    """Everything the HUD needs to draw one hand's seats, in the live HUD's shapes."""

    generation: int
    hand_id: int
    profile: str
    stat_dict: dict[int, dict[str, Any]] = field(default_factory=dict)
    table_stats: dict[str, Any] = field(default_factory=dict)
    analytics: dict[Any, Any] = field(default_factory=dict)
    elapsed_ms: float = 0.0


class _CutoffAnalytics(AnalyticsStatProvider):
    """The HUD's analytics cells, over the hands that started before one instant.

    The aggregate cache holds every hand there is, so it is not read here.
    """

    def __init__(self, cutoff: Cutoff) -> None:
        super().__init__(use_aggregate_cache=False)
        self._cutoff = cutoff

    def query_for(self, *args: Any, **kwargs: Any) -> Query:
        """The cell's own query, stopped at the cutoff."""
        return replace(super().query_for(*args, **kwargs), cutoff=self._cutoff)


def _end_read(db: Any) -> None:
    """End the read's transaction on the worker's own connection.

    PostgreSQL and MySQL open one with the first SELECT; left open between
    reads, the connection would sit idle in a transaction for as long as the
    worker lives, and maintenance that switches it to autocommit would fail.
    Not on SQLite: a SELECT opens no transaction there, and fpdb's commit
    retries a busy or broken connection with one-second sleeps, which would
    stall a read that already succeeded.
    """
    commit = getattr(db, "commit", None)
    if not callable(commit) or getattr(db, "connection", None) is None:
        return
    if getattr(db, "backend", None) == getattr(db, "SQLITE", object()):
        return
    try:
        commit()
    except Exception:  # noqa: BLE001 - the read itself succeeded or was already reported.
        log.exception("The replay HUD worker could not end its read transaction")


def live_session_reason(db: Any, player_ids: Sequence[int], now: float | None = None) -> str:
    """Why the post-session panel must stay shut, or ``""`` when it may open.

    The Replayer is a post-session review screen (``docs/fair-play.md``), and this
    panel reconstructs a player's history: beside a session still being played it
    would sit next to play, which is exactly what the epic refuses. What "a
    session in progress" means is already decided by the Session Guard (#395:
    the last session, while its last hand is less than the gap old), so that rule
    is asked here instead of a second one being written.

    It fails closed: a check that cannot run returns a reason, and ``player_ids``
    holding none of the user's own identities means no session is known -- the
    Session Guard's own reading, not a guess.
    """
    ids = sorted({int(player_id) for player_id in player_ids})
    if not ids:
        return ""
    try:
        session = session_guard.load_current_session(
            session_guard.fetch_since(db, ids),
            time.time() if now is None else now,
        )
    except Exception as exc:  # noqa: BLE001 - the panel stays shut rather than guess
        log.warning("The replay HUD could not check whether a session is in progress", exc_info=True)
        return _("the session in progress could not be checked ({error})").format(error=exc)
    if session is None:
        return ""
    return _("a session is in progress: this panel is a post-session reconstruction")


def read_hand(db: Any, config: Any, request: ReplayHudRequest) -> ReplayHudAnswer:
    """Read everything one hand's HUD shows; the only function here that queries."""
    started = time.monotonic()
    question = request.question
    stat_dict = stats_before_hand(db, question)
    mark_players_with_notes(db, stat_dict)
    table_stats = table_stats_before_hand(db, question.hand_id)
    bindings = bindings_from_config(config, stat_set=request.profile)
    analytics: dict[Any, Any] = {}
    if bindings:
        provider = _CutoffAnalytics(Cutoff(question.cutoff))
        analytics = provider.compute_for_stat_dict(db, bindings, stat_dict, site=request.site)
    return ReplayHudAnswer(
        generation=request.generation,
        hand_id=question.hand_id,
        profile=request.profile,
        stat_dict=stat_dict,
        table_stats=table_stats,
        analytics=analytics,
        elapsed_ms=(time.monotonic() - started) * 1000.0,
    )


class ReplayHudWorker(QThread):
    """Own the replay HUD's read connection and answer the newest request."""

    answered = Signal(object)
    failed = Signal(object, str)
    unavailable = Signal(str)

    def __init__(
        self,
        config: Any,
        parent: QObject | None = None,
        db_factory: Callable[..., Any] | None = None,
        read: Callable[[Any, Any, ReplayHudRequest], ReplayHudAnswer] | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._db_factory = db_factory or Database.Database
        self._read = read or read_hand
        self._database: Any = None
        self._requests: Queue[ReplayHudRequest | None] = Queue()
        # Set by stop(), looked at between reads: a closed window must not leave
        # a thread behind waiting on an empty queue.
        self._stopping = threading.Event()
        self._unavailable_announced = False

    def submit(self, request: ReplayHudRequest) -> None:
        """Queue one request; the ones before it are no longer wanted."""
        self._requests.put(request)

    def run(self) -> None:
        """Open the connection here, answer the newest request, close on the way out."""
        while not self._stopping.is_set():
            if self._database is None and not self._connect():
                continue
            request = self._newest_request()
            if request is not None:
                self._serve(request)
        self._disconnect()

    def _connect(self) -> bool:
        """Open this thread's own read connection, or wait before trying again."""
        try:
            self._database = self._db_factory(self._config)
        except Exception as exc:  # noqa: BLE001 - a worker thread must not raise
            self._announce_unavailable(str(exc))
            self._stopping.wait(DB_RETRY_SECONDS)
            return False
        self._unavailable_announced = False
        return True

    def _disconnect(self) -> None:
        _close(self._database)
        self._database = None

    def _announce_unavailable(self, message: str) -> None:
        """Say once that the database cannot be reached, not at every attempt."""
        if not self._unavailable_announced:
            self._unavailable_announced = True
            self.unavailable.emit(message)

    def _newest_request(self) -> ReplayHudRequest | None:
        """Wait for a request, and skip to the last one queued behind it."""
        try:
            newest = self._requests.get(timeout=QUEUE_POLL_SECONDS)
        except Empty:
            return None
        while not self._requests.empty():
            newest = self._requests.get_nowait()
        return None if self._stopping.is_set() else newest

    def _serve(self, request: ReplayHudRequest) -> None:
        """Answer one request, and drop the connection when it is what failed."""
        database = self._database
        try:
            answer = self._read(database, self._config, request)
        except Exception as exc:  # noqa: BLE001 - reported to the window, never raised
            log.warning("The replay HUD could not read hand %s", request.question.hand_id, exc_info=True)
            self.failed.emit(request, str(exc))
            if _connection_lost(database, exc):
                self._disconnect()
        else:
            self.answered.emit(answer)
        finally:
            _end_read(database)

    def stop(self) -> None:
        """Ask the thread to finish its current read and leave; bounded by one read."""
        if self.isFinished():
            return
        self._stopping.set()
        self._requests.put(None)
        if not self.wait(15000):
            log.warning("The replay HUD worker did not stop within 15s")


def _connection_lost(db: Any, exc: BaseException) -> bool:
    """Whether a failed read means the connection is gone rather than the query."""
    from fpdb_3_legacy.db_reconnect import is_connection_lost  # noqa: PLC0415 - one branch only

    try:
        return is_connection_lost(int(getattr(db, "backend", 0) or 0), exc)
    except Exception:  # noqa: BLE001 - the classification is best-effort
        return False


def _close(db: Any) -> None:
    """Close the worker's connection, whatever state it is in."""
    disconnect = getattr(db, "disconnect", None)
    if not callable(disconnect):
        return
    try:
        disconnect()
    except Exception:  # noqa: BLE001 - a broken connection is already gone
        log.debug("The replay HUD worker could not close its connection", exc_info=True)


class ReplayHudService(QObject):
    """The Qt side of the reads: what is being asked, and what was answered.

    One service per Replayer. The worker starts with the first question and stops
    when the control is switched off or the window closes.
    """

    #: The answer to the current question arrived, or it failed.
    changed = Signal()

    def __init__(
        self,
        config: Any,
        parent: QObject | None = None,
        db_factory: Callable[..., Any] | None = None,
        read: Callable[[Any, Any, ReplayHudRequest], ReplayHudAnswer] | None = None,
    ) -> None:
        super().__init__(parent)
        self._setup = (config, db_factory, read)
        self._worker: ReplayHudWorker | None = None
        self._generation = 0
        self._current: tuple[int, str] | None = None
        self._answers: OrderedDict[tuple[int, str], ReplayHudAnswer] = OrderedDict()
        self._error = ""

    @property
    def running(self) -> bool:
        """Whether the worker is up."""
        return self._worker is not None

    @property
    def answer(self) -> ReplayHudAnswer | None:
        """The answer to the current question, or ``None`` until there is one."""
        return self._answers.get(self._current) if self._current is not None else None

    @property
    def state(self) -> str:
        """Where the current question stands."""
        if self.answer is not None:
            return HUD_READY
        return HUD_ERROR if self._error else HUD_LOADING

    @property
    def error(self) -> str:
        """Why the current question has no answer, or ``""``."""
        return self._error

    def ask(self, question: ReplayHudQuestion, *, profile: str, site: str = "") -> None:
        """Make this the current question, reading it unless its answer is still held."""
        key = (question.hand_id, profile)
        if key == self._current and not self._error:
            return
        self._current = key
        self._error = ""
        self._generation += 1
        if key in self._answers:
            self._answers.move_to_end(key)
            return
        self._ensure_worker().submit(ReplayHudRequest(self._generation, question, profile, site))

    def leave(self) -> None:
        """No hand is being asked about: whatever is still being read is not wanted."""
        self._current = None
        self._error = ""
        self._generation += 1

    def stop(self) -> None:
        """Stop the worker and forget every answer."""
        self.leave()
        self._answers.clear()
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.stop()

    def _ensure_worker(self) -> ReplayHudWorker:
        """The worker, started on first use."""
        if self._worker is None:
            config, db_factory, read = self._setup
            worker = ReplayHudWorker(config, self, db_factory, read)
            worker.answered.connect(self._on_answered)
            worker.failed.connect(self._on_failed)
            worker.unavailable.connect(self._on_unavailable)
            worker.start()
            self._worker = worker
        return self._worker

    def _on_answered(self, answer: ReplayHudAnswer) -> None:
        """Keep the answer to the current question, drop any other."""
        if answer.generation != self._generation:
            return
        self._answers[(answer.hand_id, answer.profile)] = answer
        while len(self._answers) > ANSWERS_KEPT:
            self._answers.popitem(last=False)
        self._error = ""
        log.info("replay HUD: hand %s read in %.0f ms", answer.hand_id, answer.elapsed_ms)
        self.changed.emit()

    def _on_failed(self, request: ReplayHudRequest, message: str) -> None:
        """Report a failed read of the current question."""
        if request.generation == self._generation:
            self._error = message or _("the read failed")
            self.changed.emit()

    def _on_unavailable(self, message: str) -> None:
        """The database cannot be reached: the HUD says so, not a dialog."""
        if self._current is not None:
            self._error = message
            self.changed.emit()


__all__ = [
    "HUD_ERROR",
    "HUD_LOADING",
    "HUD_READY",
    "ReplayHudAnswer",
    "ReplayHudRequest",
    "ReplayHudService",
    "ReplayHudWorker",
    "live_session_reason",
    "read_hand",
]
