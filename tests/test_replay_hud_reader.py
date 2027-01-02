"""The replay HUD's reads (#986): one per hand, off the UI thread, and never a stale one."""

from __future__ import annotations

import calendar
import threading
from datetime import UTC, datetime
from typing import Any

import pytest

from fpdb_3_legacy import replay_hud_reader as reader
from fpdb_3_legacy import session_guard
from fpdb_3_legacy.replay_hud_stats import ReplayHudQuestion
from tests.helpers.hud_point_in_time import HERO, seed

pytestmark = pytest.mark.qt

TIMEOUT_MS = 5000


def question(hand_id: int) -> ReplayHudQuestion:
    return ReplayHudQuestion(hand_id, datetime(2026, 5, 1, 12))


class FakeDatabase:
    """A connection the stand-in reads never use."""

    def __init__(self) -> None:
        self.closed = False

    def disconnect(self) -> None:
        self.closed = True


class Reads:
    """A stand-in for the read: what was asked, held or failed on demand."""

    def __init__(self) -> None:
        self.asked: list[tuple[int, str]] = []
        self.threads: set[Any] = set()
        self.started = threading.Event()
        self.gate: threading.Event | None = None
        self.failure: Exception | None = None

    def __call__(self, _db: Any, _config: Any, request: reader.ReplayHudRequest) -> reader.ReplayHudAnswer:
        self.asked.append((request.question.hand_id, request.profile))
        self.threads.add(threading.current_thread())
        self.started.set()
        if self.gate is not None:
            assert self.gate.wait(TIMEOUT_MS / 1000)
        if self.failure is not None:
            raise self.failure
        return reader.ReplayHudAnswer(request.generation, request.question.hand_id, request.profile)


@pytest.fixture
def reads() -> Reads:
    return Reads()


@pytest.fixture
def databases() -> list[FakeDatabase]:
    return []


@pytest.fixture
def service(qapp, reads, databases):  # pylint: disable=unused-argument  # the service needs an application
    def connect(_config: Any) -> FakeDatabase:
        databases.append(FakeDatabase())
        return databases[-1]

    made = reader.ReplayHudService(None, db_factory=connect, read=reads)
    yield made
    if reads.gate is not None:
        reads.gate.set()
    made.stop()


def test_a_hand_is_read_once_and_off_the_ui_thread(qtbot, service, reads) -> None:
    with qtbot.waitSignal(service.changed, timeout=TIMEOUT_MS):
        service.ask(question(1), profile="core")
        assert (service.state, service.answer) == (reader.HUD_LOADING, None)

    assert service.state == reader.HUD_READY
    assert service.answer.hand_id == 1
    service.ask(question(1), profile="core")
    assert reads.asked == [(1, "core")]
    assert threading.current_thread() not in reads.threads


def test_going_back_to_a_hand_finds_its_answer(qtbot, service, reads) -> None:
    for hand_id in (1, 2):
        with qtbot.waitSignal(service.changed, timeout=TIMEOUT_MS):
            service.ask(question(hand_id), profile="core")

    service.ask(question(1), profile="core")

    assert service.answer.hand_id == 1
    assert reads.asked == [(1, "core"), (2, "core")]


def test_another_profile_is_another_read(qtbot, service, reads) -> None:
    for profile in ("core", "other"):
        with qtbot.waitSignal(service.changed, timeout=TIMEOUT_MS):
            service.ask(question(1), profile=profile)

    assert reads.asked == [(1, "core"), (1, "other")]


def test_an_answer_to_a_hand_left_behind_is_never_shown(qtbot, service, reads) -> None:
    reads.gate = threading.Event()
    service.ask(question(1), profile="core")
    assert reads.started.wait(TIMEOUT_MS / 1000)
    for hand_id in (2, 3, 4):
        service.ask(question(hand_id), profile="core")

    with qtbot.waitSignal(service.changed, timeout=TIMEOUT_MS):
        reads.gate.set()

    assert service.answer.hand_id == 4
    assert reads.asked == [(1, "core"), (4, "core")], "the hands passed on the way are not read"


def test_a_failed_read_says_why_and_the_next_one_works(qtbot, service, reads) -> None:
    reads.failure = RuntimeError("no such column")
    with qtbot.waitSignal(service.changed, timeout=TIMEOUT_MS):
        service.ask(question(1), profile="core")
    assert (service.state, service.error) == (reader.HUD_ERROR, "no such column")

    reads.failure = None
    with qtbot.waitSignal(service.changed, timeout=TIMEOUT_MS):
        service.ask(question(1), profile="core")
    assert service.state == reader.HUD_READY


def test_a_database_that_cannot_be_reached_is_reported(qtbot) -> None:
    def refuse(_config: Any) -> Any:
        raise RuntimeError("connection refused")

    service = reader.ReplayHudService(None, db_factory=refuse)
    try:
        with qtbot.waitSignal(service.changed, timeout=TIMEOUT_MS):
            service.ask(question(1), profile="core")
        assert (service.state, service.error) == (reader.HUD_ERROR, "connection refused")
    finally:
        service.stop()


def test_stopping_ends_the_thread_and_closes_the_connection(qtbot, service, databases) -> None:
    with qtbot.waitSignal(service.changed, timeout=TIMEOUT_MS):
        service.ask(question(1), profile="core")
    worker = service._worker

    service.stop()

    assert worker.isFinished()
    assert not service.running
    assert service.answer is None
    assert [database.closed for database in databases] == [True]


@pytest.fixture
def session_instants():
    return (
        datetime(2026, 5, 1, 14, 10, tzinfo=UTC).timestamp(),
        datetime(2026, 6, 1, tzinfo=UTC).timestamp(),
    )


def test_the_session_guard_decides_whether_the_hud_may_open(fresh_db, monkeypatch, session_instants) -> None:
    seed(fresh_db)
    in_play, expired = session_instants
    assert reader.live_session_reason(fresh_db, []) == ""
    assert reader.live_session_reason(fresh_db, [HERO], now=in_play)
    assert reader.live_session_reason(fresh_db, [HERO], now=expired) == ""

    def broken(*_args: Any) -> Any:
        raise RuntimeError("the guard cannot read")

    monkeypatch.setattr(session_guard, "fetch_since", broken)
    assert reader.live_session_reason(fresh_db, [HERO], now=in_play), "a check that cannot run keeps the HUD shut"


def test_session_scenario_consumes_explicit_utc_instants(fresh_db, monkeypatch, session_instants) -> None:
    consumed = []
    original = reader.live_session_reason

    def observe(db, ids, now=None):
        consumed.append(now)
        return original(db, ids, now=now)

    monkeypatch.setattr(reader, "live_session_reason", observe)
    test_the_session_guard_decides_whether_the_hud_may_open(fresh_db, monkeypatch, session_instants)
    assert consumed == [
        None,
        calendar.timegm((2026, 5, 1, 14, 10, 0)),
        calendar.timegm((2026, 6, 1, 0, 0, 0)),
        calendar.timegm((2026, 5, 1, 14, 10, 0)),
    ]


@pytest.mark.parametrize(("backend", "commits"), [(1, 1), (0, 0)])
def test_a_read_leaves_no_transaction_open_on_a_server(backend: int, commits: int) -> None:
    class Server:
        SQLITE = 0
        connection = object()
        done = 0

        def __init__(self, kind: int) -> None:
            self.backend = kind

        def commit(self) -> None:
            self.done += 1
            raise RuntimeError("the connection went away")

    server = Server(backend)
    reader._end_read(server)
    assert server.done == commits
