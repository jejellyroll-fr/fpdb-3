"""Reading the dynamic replay HUD's statistics off the UI thread (#986).

The panel of #986 is drawn from data a database read produced. Two rules shape
this module, and both come from what a replay costs:

* **Never on the thread that paints.** A read of a whole table is a handful of
  statements over years of hands; the Replayer repaints on every step and every
  frame of a fold animation. So :class:`ReplayHudWorker` owns the reads and its
  own connection (``Database.Database``, opened and closed in its own thread),
  and the Qt side only ever reads a finished :class:`ReplayHudAnswer`.
* **Never for a frame nobody is looking at any more.** Seeking fast, changing
  profile, changing hand or closing the window all make a read obsolete.
  :class:`ReplayHudService` numbers every read (:attr:`ReplayHudService.generation`),
  ignores answers that do not carry the current number, and remembers the
  populations it already read, so walking back over the same frames costs no
  round trip at all. The worker drops requests a newer one has already
  superseded before it reads them.

The statistics themselves are :class:`~fpdb_3_legacy.hud_point_in_time.ReplayStatsProvider`'s
(#985): this module calls it with the specs the Replayer built from
:mod:`fpdb_3_legacy.replay_context` (#984) and never queries the database itself.
:meth:`ReplayHudWorker.read_once` is the one call that touches a connection, and
it is kept public so a test can run a read without a thread.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from queue import Empty, Queue
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

from fpdb_3_legacy import Database, session_guard
from fpdb_3_legacy.hud_point_in_time import PointInTimeStats, ReplayStatsProvider
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_hud_model import HUD_ERROR, HUD_LOADING, HUD_READY
from fpdb_3_legacy.replay_population import ReplayPopulationSpec

log = get_logger("replay_hud")

#: How long the worker waits between attempts to open its connection.
DB_RETRY_SECONDS = 5.0
#: How long an idle worker blocks on its queue before checking whether it should stop.
QUEUE_POLL_SECONDS = 0.2


@dataclass(frozen=True)
class ReplayHudRequest:
    """One read the panel needs: which populations, which stats, for which frame.

    ``generation`` is the service's number. It is carried through to the answer
    so an answer for a hand, a profile or a step that has been left behind can be
    recognised and dropped instead of painted.
    """

    generation: int
    hand_key: str
    profile: str
    specs: tuple[ReplayPopulationSpec, ...]
    names: tuple[str, ...] | None = None
    frame_index: int | None = None

    @property
    def key(self) -> tuple[str, str]:
        """What the request is about: one hand, under one profile."""
        return (self.hand_key, self.profile)


@dataclass(frozen=True)
class ReplayHudAnswer:
    """What one read answered, and why it answered nothing.

    ``readouts`` maps every population that was read to its result, keyed by
    :meth:`ReplayPopulationSpec.key`, so the Qt side can look one seat's values
    up without knowing how the provider grouped them.
    """

    generation: int
    hand_key: str
    profile: str
    readouts: dict[str, PointInTimeStats] = field(default_factory=dict)
    frame_index: int | None = None
    elapsed_ms: float = 0.0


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


class ReplayHudWorker(QThread):
    """Own the replay HUD's read connection and answer one request at a time."""

    answered = Signal(object)
    failed = Signal(object, str)
    unavailable = Signal(str)

    def __init__(
        self,
        config: Any,
        parent: QObject | None = None,
        db_factory: Callable[..., Any] | None = None,
        provider_factory: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._db_factory = db_factory or Database.Database
        self._provider_factory = provider_factory or ReplayStatsProvider
        self._provider: Any = None
        self._requests: Queue[ReplayHudRequest | None] = Queue()
        self._newest: dict[tuple[str, str], int] = {}
        # Set by stop(), waited on by run() between reads: a closed window must
        # not leave a thread behind waiting on an empty queue.
        self._stopping = threading.Event()
        self._unavailable_announced = False
        self.dropped = 0

    # -- submission --------------------------------------------------------

    def submit(self, request: ReplayHudRequest) -> None:
        """Queue one request, and remember it as the newest of its hand and profile."""
        self._newest[request.key] = max(request.generation, self._newest.get(request.key, 0))
        self._requests.put(request)

    def forget(self, hand_key: str) -> None:
        """Drop what is remembered about a hand nobody is looking at any more."""
        for key in [key for key in self._newest if key[0] == hand_key]:
            del self._newest[key]

    def _newest_of(self, requests: Sequence[ReplayHudRequest | None]) -> list[ReplayHudRequest]:
        """The newest request of each hand and profile, dropping the superseded ones.

        A burst of steps -- an autoplay hand, a scroll of the slider -- queues
        several reads of the same table. All but the last describe a frame that
        has already gone by, so they are dropped here rather than read and
        discarded on arrival (#986: no work for a generation nobody wants).
        """
        newest: dict[tuple[str, str], ReplayHudRequest] = {}
        for request in requests:
            if request is None:
                continue
            current = newest.get(request.key)
            if current is None or request.generation >= current.generation:
                newest[request.key] = request
        kept = list(newest.values())
        dropped = sum(1 for request in requests if request is not None) - len(kept)
        self.dropped += max(0, dropped)
        if dropped > 0:
            log.debug("replay HUD: %d superseded read(s) dropped before running", dropped)
        return kept

    def _drain(self) -> list[ReplayHudRequest | None]:
        """Everything already queued, without waiting for anything new."""
        drained: list[ReplayHudRequest | None] = []
        while True:
            try:
                drained.append(self._requests.get_nowait())
            except Empty:
                return drained

    # -- one read ----------------------------------------------------------

    def read_once(self, db: Any, request: ReplayHudRequest) -> ReplayHudAnswer:
        """Read every population of one request from ``db``; the one database call.

        Public so a test can run the read the worker would run without starting a
        thread, and so an integration test can point it at a real database.
        """
        if self._provider is None:
            self._provider = self._provider_factory()
        started = time.monotonic()
        specs = list(request.specs)
        results = self._provider.stats_for_seats(db, specs, names=request.names or None)
        readouts = {spec.key(): results[spec.player] for spec in specs if spec.player in results}
        return ReplayHudAnswer(
            generation=request.generation,
            hand_key=request.hand_key,
            profile=request.profile,
            readouts=readouts,
            frame_index=request.frame_index,
            elapsed_ms=(time.monotonic() - started) * 1000.0,
        )

    # -- the thread --------------------------------------------------------

    def run(self) -> None:
        """Open the connection here, answer the newest request, close on the way out."""
        database: Any = None
        while not self._stopping.is_set():
            if database is None:
                database = self._connect()
                if database is None:
                    continue
            request = self._next_request()
            if request is None:
                break
            database = self._serve(database, [request, *self._drain()])
        _close(database)

    def _connect(self) -> Any:
        """Open this thread's own read connection, or wait before trying again."""
        try:
            database = self._db_factory(self.config)
        except Exception as exc:  # noqa: BLE001 - a worker thread must not raise
            if not self._unavailable_announced:
                self.unavailable.emit(str(exc))
                self._unavailable_announced = True
            self._stopping.wait(DB_RETRY_SECONDS)
            return None
        self._unavailable_announced = False
        return database

    def _next_request(self) -> ReplayHudRequest | None:
        """The next queued request, the stop sentinel, or ``None`` when stopping."""
        while not self._stopping.is_set():
            try:
                return self._requests.get(timeout=QUEUE_POLL_SECONDS)
            except Empty:
                continue
        return None

    def _serve(self, database: Any, batch: Sequence[ReplayHudRequest | None]) -> Any:
        """Answer the newest request of each hand and profile; ``None`` once the connection is gone."""
        for request in self._newest_of(batch):
            if self._is_stale(request):
                self.dropped += 1
                continue
            try:
                answer = self.read_once(database, request)
            except Exception as exc:  # noqa: BLE001 - reported to the window, never raised
                self.failed.emit(request, str(exc))
                if _connection_lost(database, exc):
                    if not self._unavailable_announced:
                        self.unavailable.emit(str(exc))
                        self._unavailable_announced = True
                    _close(database)
                    return None
            else:
                self.answered.emit(answer)
            finally:
                _end_read(database)
        return database

    def _is_stale(self, request: ReplayHudRequest) -> bool:
        """Whether a newer request for this hand and profile has already arrived."""
        return request.generation < self._newest.get(request.key, request.generation)

    def stop(self) -> None:
        """Ask the thread to finish its current read and leave; bounded by one statement."""
        if self._stopping.is_set() and self.isFinished():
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
    """The Qt side of the panel: which reads are current, and what they answered.

    One service per Replayer. It owns the worker (started on the first read,
    stopped when the control is switched off or the window closes), remembers
    every population it has already read for the current hand and profile, and
    answers :meth:`readout` with ``None`` while a read is in flight -- which the
    view shows as *loading*, never as a number from somewhere else.
    """

    #: A read answered, failed, or was invalidated: the window rebuilds its panel.
    changed = Signal()

    def __init__(
        self,
        config: Any,
        parent: QObject | None = None,
        db_factory: Callable[..., Any] | None = None,
        provider_factory: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._db_factory = db_factory
        self._provider_factory = provider_factory
        self._worker: ReplayHudWorker | None = None
        self._generation = 0
        self._cache: dict[tuple[str, str, str], PointInTimeStats] = {}
        self._inflight: set[tuple[str, str, str]] = set()
        self._hand_key: str | None = None
        self._profile = ""
        self._error = ""
        self._answered = 0

    # -- state -------------------------------------------------------------

    @property
    def generation(self) -> int:
        """The number of the reads that are current; an older answer is dropped."""
        return self._generation

    @property
    def state(self) -> str:
        """``ready`` once anything was read, ``error`` after a failure, else ``loading``."""
        if self._error:
            return HUD_ERROR
        if self._answered:
            return HUD_READY
        return HUD_LOADING

    @property
    def error(self) -> str:
        """Why the last read failed, or ``""``."""
        return self._error

    @property
    def running(self) -> bool:
        """Whether the worker is up, which is what the control switches."""
        return self._worker is not None

    def readout(self, spec: ReplayPopulationSpec) -> PointInTimeStats | None:
        """One population's result, or ``None`` when it has not been read yet."""
        return self._cache.get((self._hand_key or "", self._profile, spec.key()))

    # -- lifecycle ---------------------------------------------------------

    def begin(self, hand_key: str, profile: str) -> None:
        """Start a hand or a profile: new generation, and nothing else is current.

        The populations already read for *this* hand and profile are kept, so
        stepping back over a spot the user has already seen costs nothing; a
        change of hand or profile drops what no longer describes the panel.
        """
        if (hand_key, profile) == (self._hand_key, self._profile):
            return
        self._generation += 1
        self._hand_key = hand_key
        self._profile = profile
        self._inflight.clear()
        self._error = ""
        self._answered = 0
        for key in [key for key in self._cache if key[:2] != (hand_key, profile)]:
            del self._cache[key]
        if self._worker is not None:
            self._worker.forget(hand_key)

    def invalidate(self, reason: str = "") -> None:
        """Drop everything read so far: a profile change, a rebuild or a new import."""
        self._generation += 1
        dropped = len(self._cache)
        self._cache.clear()
        self._inflight.clear()
        self._error = ""
        self._answered = 0
        if dropped:
            log.info("replay HUD: %d population(s) dropped (%s)", dropped, reason or "no reason given")
        self.changed.emit()

    def stop(self) -> None:
        """Stop the worker and release what it held; the control being off frees all of it."""
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.stop()
        self._cache.clear()
        self._inflight.clear()
        self._generation += 1
        self._answered = 0
        self._error = ""

    # -- reading -----------------------------------------------------------

    def ensure(self, specs: Sequence[ReplayPopulationSpec], names: Sequence[str] | None = None) -> None:
        """Ask for the populations of these seats, minus the ones already known.

        A spec already read under the current generation is not asked for again;
        one already in flight is not queued twice. A request that names nothing
        new sends nothing at all, which is what makes a repeated frame free.
        """
        if self._hand_key is None:
            return
        wanted: list[ReplayPopulationSpec] = []
        for spec in specs:
            key = (self._hand_key, self._profile, spec.key())
            if key in self._cache or key in self._inflight:
                continue
            self._inflight.add(key)
            wanted.append(spec)
        if not wanted:
            return
        self._ensure_worker().submit(
            ReplayHudRequest(
                generation=self._generation,
                hand_key=self._hand_key,
                profile=self._profile,
                specs=tuple(wanted),
                names=tuple(names) if names is not None else None,
            )
        )

    def _ensure_worker(self) -> ReplayHudWorker:
        """The worker, started on first use."""
        if self._worker is None:
            worker = ReplayHudWorker(
                self.config,
                parent=self,
                db_factory=self._db_factory,
                provider_factory=self._provider_factory,
            )
            worker.answered.connect(self._on_answered)
            worker.failed.connect(self._on_failed)
            worker.unavailable.connect(self._on_unavailable)
            worker.start()
            self._worker = worker
        return self._worker

    def _on_answered(self, answer: ReplayHudAnswer) -> None:
        """Keep a current answer, drop a superseded one."""
        if answer.generation != self._generation or answer.hand_key != self._hand_key:
            log.debug(
                "replay HUD: dropping answer generation %d (current %d)", answer.generation, self._generation
            )
            return
        for spec_key, stats in answer.readouts.items():
            self._cache[(answer.hand_key, answer.profile, spec_key)] = stats
            self._inflight.discard((answer.hand_key, answer.profile, spec_key))
        self._error = ""
        self._answered += 1
        self.changed.emit()

    def _on_failed(self, request: ReplayHudRequest, message: str) -> None:
        """Report a failed read for the generation that asked for it."""
        if request.generation != self._generation:
            return
        for spec in request.specs:
            self._inflight.discard((request.hand_key, request.profile, spec.key()))
        self._error = message
        log.warning("replay HUD: the read for %s failed: %s", request.hand_key, message)
        self.changed.emit()

    def _on_unavailable(self, message: str) -> None:
        """The connection could not be opened: say so in the panel, not in a dialog."""
        self._error = message
        self.changed.emit()


__all__ = [
    "DB_RETRY_SECONDS",
    "live_session_reason",
    "QUEUE_POLL_SECONDS",
    "ReplayHudAnswer",
    "ReplayHudRequest",
    "ReplayHudService",
    "ReplayHudWorker",
]
