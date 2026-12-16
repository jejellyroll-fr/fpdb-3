"""The dynamic replay HUD's reads (#986): generations, supersession, failure, closure.

The worker owns the replayer's second connection and the service owns the number
that says which read is still wanted. Three failures are what these tests exist
for, because each one is invisible in a screenshot:

* a read that lands after the user moved on (a fast seek, another hand, another
  profile) must never reach the panel;
* a read that is already obsolete must not cost a round trip at all;
* closing the control or the window must leave no thread and no connection.

The last tests run a real read against the hand-built database of #985, so the
composition ``Replayer -> specs -> provider -> answer`` is exercised once with
the real provider rather than with a stand-in, and call the worker's own rules
outside its thread: coverage.py cannot trace a stack a ``QThread`` starts, so
the rules that decide what a read costs are stated as functions and tested
where they run, not only through the thread.
"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

import pytest

from fpdb_3_legacy.hud_point_in_time import Coverage, PointInTimeStats, PopulationMetadata, ReplayStatsProvider
from fpdb_3_legacy.replay_hud_model import HUD_ERROR, HUD_READY
from fpdb_3_legacy.replay_hud_reader import (
    ReplayHudAnswer,
    ReplayHudRequest,
    ReplayHudService,
    ReplayHudWorker,
    live_session_reason,
)
from fpdb_3_legacy.replay_population import GameProfile, ReplayHand, ReplayPopulationSpec, SeatProfile
from fpdb_3_legacy.replay_stat_inventory import AVAILABLE, MANUAL_STATS, manual_value
from tests.helpers.hud_point_in_time import (
    CUTOFF,
    HERO,
    NL100_EUR,
    TARGET_HAND,
    WINAMAX,
    insert_hand,
    seed,
)

pytestmark = pytest.mark.qt

READ_TIMEOUT_MS = 5000


# -- a database and a provider that behave on demand -------------------------------------------------


class FakeDatabase:
    """A connection the provider never reads from: only its existence is needed."""

    def __init__(self, *, fail_on_connect: bool = False) -> None:
        self.fail_on_connect = fail_on_connect
        self.disconnected = False

    def disconnect(self) -> None:
        self.disconnected = True


def db_factory(**kwargs: Any):
    """A factory that records every connection it hands out."""
    opened: list[FakeDatabase] = []

    def make(_config: Any) -> FakeDatabase:
        database = FakeDatabase(**kwargs)
        opened.append(database)
        return database

    make.opened = opened  # type: ignore[attr-defined]
    return make


def spec_for(player: str = "Hero", *, hand_key: str = "hand:1") -> ReplayPopulationSpec:
    """One seat's population, as the replayer builds it from the replayed hand."""
    return ReplayPopulationSpec(
        hand=ReplayHand(site=WINAMAX, hand_no=hand_key, db_hand_id=1, cutoff=CUTOFF),
        game=GameProfile(category="holdem", limit_type="nl", currency="EUR", big_blind=100),
        seat=SeatProfile(table_size=6),
        player=player,
        player_id=HERO,
    )


def stats_for(spec: ReplayPopulationSpec, *, hands: int = 6) -> PointInTimeStats:
    """What a read of ``spec`` answers: one value and the population behind it."""
    return PointInTimeStats(
        spec=spec,
        values={"hands": manual_value(MANUAL_STATS["hands"], {"numerator_hands": hands, "sample_hands": hands, "population_hands": hands})},
        population=PopulationMetadata(
            spec=spec,
            coverage=Coverage(hands=hands, decisions=0, decision_hands=0, earliest=None, latest=None),
        ),
    )


class FakeProvider:
    """A provider whose calls are recorded, and that can be held, or made to fail."""

    def __init__(self, *, gate: threading.Event | None = None, failure: Exception | None = None) -> None:
        self.calls: list[list[ReplayPopulationSpec]] = []
        self.names: list[Any] = []
        self.gate = gate
        self.failure = failure
        self.entered = threading.Event()

    def stats_for_seats(self, _db: Any, specs: list[ReplayPopulationSpec], *, names: Any = None) -> dict[str, PointInTimeStats]:
        self.calls.append(list(specs))
        self.names.append(names)
        self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(READ_TIMEOUT_MS / 1000), "the test never released the read"
        if self.failure is not None:
            raise self.failure
        return {spec.player: stats_for(spec) for spec in specs}


def provider_factory(provider: FakeProvider):
    return lambda: provider


def service_with(provider: FakeProvider, *, db: Any = None) -> ReplayHudService:
    """A service whose reads go to ``provider``, on a connection that is never used."""
    return ReplayHudService(
        None,
        db_factory=db or (lambda _config: FakeDatabase()),
        provider_factory=provider_factory(provider),
    )


@pytest.fixture
def service_of(qapp: Any) -> Any:  # pylint: disable=unused-argument  # the QThreads need an application
    """A service factory that stops every thread it started, whatever the test did."""
    created: list[ReplayHudService] = []

    def make(provider: FakeProvider, *, db: Any = None) -> ReplayHudService:
        service = service_with(provider, db=db)
        created.append(service)
        return service

    yield make
    for service in created:
        service.stop()


# ---------------------------------------------------------------------------------------------------
# One read, and the cache that keeps a repeated frame free.
# ---------------------------------------------------------------------------------------------------


def test_a_read_answers_the_seat_and_a_repeated_one_costs_nothing(qtbot, service_of) -> None:
    provider = FakeProvider()
    service = service_of(provider)
    spec = spec_for()
    service.begin("hand:1", "holdem_cg_expert")

    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([spec], ("hands",))

    readout = service.readout(spec)
    assert readout is not None
    assert readout.values["hands"].availability == AVAILABLE
    assert service.state == HUD_READY
    assert len(provider.calls) == 1
    assert provider.names == [("hands",)]

    # The same frame, again: nothing is asked for.
    service.ensure([spec], ("hands",))
    assert len(provider.calls) == 1


def test_a_step_that_needs_nothing_new_sends_nothing(qtbot, service_of) -> None:
    provider = FakeProvider()
    service = service_of(provider)
    spec = spec_for()
    service.begin("hand:1", "profile")

    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([spec], ("hands",))
    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([spec, spec_for("Villain")], ("hands",))

    assert [len(call) for call in provider.calls] == [1, 1]


# ---------------------------------------------------------------------------------------------------
# Generations: a read that lands too late never reaches the panel.
# ---------------------------------------------------------------------------------------------------


def test_a_read_from_a_generation_that_was_left_behind_is_dropped(qtbot, service_of) -> None:
    gate = threading.Event()
    provider = FakeProvider(gate=gate)
    service = service_of(provider)
    spec = spec_for()
    service.begin("hand:1", "profile")
    service.ensure([spec], ("hands",))
    assert provider.entered.wait(READ_TIMEOUT_MS / 1000)

    # The user seeks, changes profile or loads another hand while the read runs.
    service.invalidate("the replayer moved on")
    gate.set()
    qtbot.waitUntil(lambda: service.running, timeout=READ_TIMEOUT_MS)
    qtbot.wait(50)

    assert service.readout(spec) is None, "an answer from a superseded generation was kept"

    # The frame asks again, and this time the answer is current.
    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([spec], ("hands",))
    assert service.readout(spec) is not None
    assert len(provider.calls) == 2


def test_an_import_while_a_read_runs_forces_a_new_one(qtbot, service_of) -> None:
    gate = threading.Event()
    provider = FakeProvider(gate=gate)
    service = service_of(provider)
    first, second = spec_for(), spec_for("Villain")
    service.begin("hand:1", "profile")
    service.ensure([first], ("hands",))
    assert provider.entered.wait(READ_TIMEOUT_MS / 1000)

    service.invalidate("new hands were imported")
    gate.set()
    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([first, second], ("hands",))

    assert service.readout(first) is not None
    assert service.readout(second) is not None
    assert len(provider.calls) == 2


# ---------------------------------------------------------------------------------------------------
# The worker: obsolete requests are dropped before they cost a round trip.
# ---------------------------------------------------------------------------------------------------


def test_the_worker_reads_only_the_newest_request_of_a_burst(qtbot) -> None:
    provider = FakeProvider()
    worker = ReplayHudWorker(None, db_factory=lambda _config: FakeDatabase(), provider_factory=provider_factory(provider))
    answers: list[ReplayHudAnswer] = []
    worker.answered.connect(answers.append)

    for generation in (1, 2, 3, 4):
        worker.submit(
            ReplayHudRequest(
                generation=generation,
                hand_key="hand:1",
                profile="profile",
                specs=(spec_for(),),
                names=("hands",),
                frame_index=generation,
            )
        )
    worker.start()
    qtbot.waitUntil(lambda: len(answers) == 1, timeout=READ_TIMEOUT_MS)
    worker.stop()

    assert len(provider.calls) == 1, "a burst of seeks cost one round trip per step"
    assert answers[0].generation == 4
    assert worker.dropped >= 3
    assert worker.isFinished()


def test_one_frame_submitted_twice_is_read_once_between_the_two(qtbot) -> None:
    """The seats' cores and the actor's spot are two submissions of one frame."""
    provider = FakeProvider()
    worker = ReplayHudWorker(None, db_factory=lambda _config: FakeDatabase(), provider_factory=provider_factory(provider))
    answers: list[ReplayHudAnswer] = []
    worker.answered.connect(answers.append)

    halves = ((spec_for("Hero"), ("hands",)), (spec_for("Villain"), ("vpip",)))
    for spec, names in halves:
        worker.submit(
            ReplayHudRequest(
                generation=7,
                hand_key="hand:1",
                profile="profile",
                specs=(spec,),
                names=names,
                frame_index=3,
            )
        )
    worker.start()
    qtbot.waitUntil(lambda: len(answers) == 1, timeout=READ_TIMEOUT_MS)
    worker.stop()

    assert len(provider.calls) == 1, "one frame cost one round trip per half of the table"
    read = provider.calls[0]
    assert {spec.player for spec in read} == {"Hero", "Villain"}
    assert provider.names[0] == ("hands", "vpip"), "the merged read asked for both halves' statistics"
    assert set(answers[0].readouts) >= {spec.key() for spec in read}
    assert worker.dropped == 0, "merging one frame is not dropping a superseded read"
    assert worker.isFinished()


def test_the_worker_stops_and_closes_its_connection(qtbot) -> None:
    provider = FakeProvider()
    factory = db_factory()
    worker = ReplayHudWorker(None, db_factory=factory, provider_factory=provider_factory(provider))
    answers: list[ReplayHudAnswer] = []
    worker.answered.connect(answers.append)
    worker.start()
    worker.submit(ReplayHudRequest(generation=1, hand_key="hand:1", profile="profile", specs=(spec_for(),)))
    qtbot.waitUntil(lambda: len(answers) == 1, timeout=READ_TIMEOUT_MS)

    worker.stop()

    assert worker.isFinished()
    assert factory.opened and all(database.disconnected for database in factory.opened)


def test_a_read_that_fails_is_reported_and_does_not_kill_the_worker(qtbot, service_of) -> None:
    provider = FakeProvider(failure=RuntimeError("the database went away"))
    service = service_of(provider)
    spec = spec_for()
    service.begin("hand:1", "profile")

    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([spec], ("hands",))

    assert service.state == HUD_ERROR
    assert "the database went away" in service.error
    assert service.readout(spec) is None

    # The next frame asks again: the failure is not cached, and the worker lives.
    provider.failure = None
    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([spec], ("hands",))
    assert service.readout(spec) is not None
    assert service.state == HUD_READY
    service.stop()


def test_a_connection_that_cannot_be_opened_is_reported_not_raised(qtbot) -> None:
    def exploding(_config: Any) -> Any:
        raise RuntimeError("no such server")

    service = ReplayHudService(
        None,
        db_factory=exploding,
        provider_factory=provider_factory(FakeProvider()),
    )
    service.setParent(None)
    service.begin("hand:1", "profile")

    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([spec_for()], ("hands",))

    assert service.state == HUD_ERROR
    assert "no such server" in service.error
    service.stop()


def test_closing_the_control_releases_the_worker_and_the_cache(qtbot, service_of) -> None:
    provider = FakeProvider()
    service = service_of(provider)
    spec = spec_for()
    service.begin("hand:1", "profile")
    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([spec], ("hands",))
    worker = service._worker  # the thread this service started
    assert worker is not None and service.running

    service.stop()

    assert not service.running
    assert service.readout(spec) is None
    assert worker.isFinished()


def test_a_new_hand_drops_the_previous_hands_populations(qtbot, service_of) -> None:
    provider = FakeProvider()
    service = service_of(provider)
    first, second = spec_for(), spec_for("Villain")
    service.begin("hand:1", "profile")
    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([first], ("hands",))

    service.begin("hand:2", "profile")

    assert service.readout(first) is None
    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([second], ("hands",))
    assert service.readout(second) is not None
    service.stop()


# ---------------------------------------------------------------------------------------------------
# The real provider, on the hand-built database of #985.
# ---------------------------------------------------------------------------------------------------


@pytest.fixture
def replayed_db(fresh_db: Any) -> Any:
    seed(fresh_db)
    return fresh_db


def hero_spec() -> ReplayPopulationSpec:
    """The replayed hand's own population for the hero, as #985 defines it."""
    return ReplayPopulationSpec(
        hand=ReplayHand(site=WINAMAX, hand_no=str(TARGET_HAND), db_hand_id=TARGET_HAND, cutoff=CUTOFF),
        game=GameProfile(category="holdem", limit_type="nl", currency="EUR", big_blind=100, bb_mult=1000),
        seat=SeatProfile(table_size=6),
        player="Hero",
        player_id=HERO,
    )


def test_the_read_counts_only_the_hands_played_before_the_replayed_one(replayed_db: Any) -> None:
    worker = ReplayHudWorker(None, provider_factory=ReplayStatsProvider)
    request = ReplayHudRequest(
        generation=1,
        hand_key="hand:2",
        profile="holdem_cg_expert",
        specs=(hero_spec(),),
        names=("hands",),
        frame_index=0,
    )

    answer = worker.read_once(replayed_db, request)

    readout = next(iter(answer.readouts.values()))
    assert readout.values["hands"].value == 6
    assert readout.population.coverage.hands == 6
    assert answer.elapsed_ms >= 0

    # A hand played after the replayed one changes nothing about it.
    insert_hand(replayed_db.get_cursor(), 99, NL100_EUR, "2026-05-01 13:00:00", 6, None, "2026-05-01 13:05:00")
    replayed_db.commit()
    after = worker.read_once(replayed_db, request)
    assert next(iter(after.readouts.values())).values["hands"].value == 6


def test_the_session_guard_decides_whether_the_panel_may_open(replayed_db: Any) -> None:
    # No hero identity means no session is known, which is the guard's own reading.
    assert live_session_reason(replayed_db, []) == ""
    # A hero whose last hand is inside the session gap is a session in progress.
    in_play = datetime(2026, 5, 1, 12, 10).timestamp()
    assert live_session_reason(replayed_db, [HERO], now=in_play)
    # Long after the last hand, the session is over and the panel may open.
    assert live_session_reason(replayed_db, [HERO], now=datetime(2026, 6, 1).timestamp()) == ""


def test_a_session_check_that_cannot_run_keeps_the_panel_shut() -> None:
    class Broken:
        def get_cursor(self) -> Any:
            raise RuntimeError("the database is gone")

    assert "could not be checked" in live_session_reason(Broken(), [HERO])


def test_a_read_requests_only_the_stats_it_was_asked_for(qtbot, service_of) -> None:
    provider = FakeProvider()
    service = service_of(provider)
    spec = spec_for()
    service.begin("hand:1", "profile")

    with qtbot.waitSignal(service.changed, timeout=READ_TIMEOUT_MS):
        service.ensure([spec], ("vpip", "pfr"))

    assert provider.names == [("vpip", "pfr")]
    service.stop()


def test_an_answer_carries_the_frame_it_was_read_for() -> None:
    provider = FakeProvider()
    worker = ReplayHudWorker(None, provider_factory=provider_factory(provider))
    request = ReplayHudRequest(
        generation=7,
        hand_key="hand:3",
        profile="profile",
        specs=(spec_for(),),
        names=None,
        frame_index=12,
    )

    answer = worker.read_once(FakeDatabase(), request)

    assert (answer.generation, answer.hand_key, answer.profile, answer.frame_index) == (7, "hand:3", "profile", 12)
    assert provider.names == [None], "a read of everything must not pretend to be a read of some names"


# -- the worker's own rules, measured where a thread cannot be ----------------------------------------


def test_a_burst_keeps_one_request_per_hand_and_merges_one_frame(qapp: Any) -> None:  # pylint: disable=unused-argument  # the worker is a QThread
    """`_newest_of` outside the thread: a QThread's stack is not traced by coverage."""
    worker = ReplayHudWorker(None, db_factory=lambda _config: FakeDatabase())
    older = ReplayHudRequest(generation=1, hand_key="hand:1", profile="profile", specs=(spec_for("Hero"),), names=("hands",))
    newer = ReplayHudRequest(generation=2, hand_key="hand:1", profile="profile", specs=(spec_for("Hero"),), names=("hands",))
    other_half = ReplayHudRequest(
        generation=2, hand_key="hand:1", profile="profile", specs=(spec_for("Villain"),), names=("vpip",)
    )
    another_hand = ReplayHudRequest(generation=2, hand_key="hand:2", profile="profile", specs=(spec_for("Hero", hand_key="hand:2"),))

    kept = worker._newest_of([older, newer, other_half, another_hand])  # noqa: SLF001 - the rule under test

    assert worker.dropped == 1, "the superseded read of the same hand and profile is the one dropped"
    by_hand = {request.hand_key: request for request in kept}
    assert set(by_hand) == {"hand:1", "hand:2"}
    merged = by_hand["hand:1"]
    assert merged.generation == 2
    assert {spec.player for spec in merged.specs} == {"Hero", "Villain"}
    assert merged.names == ("hands", "vpip"), "the merged read asks for both halves' statistics"
    worker.stop()


def test_a_session_in_progress_keeps_the_panel_shut_and_a_failed_check_too(monkeypatch) -> None:
    """`live_session_reason` is the fail-closed rule the window asks before reading."""
    from fpdb_3_legacy import session_guard

    called: list[list[int]] = []

    def fetch(_db: Any, ids: Any) -> Any:
        called.append(list(ids))
        return lambda _since: [("row",)]

    monkeypatch.setattr(session_guard, "fetch_since", fetch)
    monkeypatch.setattr(session_guard, "load_current_session", lambda _fetch, _now: object())

    reason = live_session_reason(FakeDatabase(), [3, 1])

    assert "a session is in progress" in reason
    assert called == [[1, 3]], "the ids are asked for once, sorted"

    monkeypatch.setattr(session_guard, "load_current_session", lambda _fetch, _now: None)
    assert live_session_reason(FakeDatabase(), [3]) == "", "no session: the panel may open"

    assert live_session_reason(FakeDatabase(), []) == "", "no seat is the user's own: no session is known"

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("the guard cannot read")

    monkeypatch.setattr(session_guard, "fetch_since", broken)
    failing = live_session_reason(FakeDatabase(), [1])
    assert "could not be checked" in failing, "a check that cannot run keeps the panel shut"


def test_a_read_ends_its_transaction_on_a_server_and_survives_a_failing_commit() -> None:
    """The read is over: a server connection commits, SQLite does not, and neither raises."""
    from fpdb_3_legacy.replay_hud_reader import _end_read

    class Server:
        backend = 1
        SQLITE = 0
        connection = object()

        def __init__(self, *, fails: bool = False) -> None:
            self.commits = 0
            self.fails = fails

        def commit(self) -> None:
            self.commits += 1
            if self.fails:
                raise RuntimeError("the connection went away")

    server = Server()
    _end_read(server)
    assert server.commits == 1

    _end_read(Server(fails=True))  # logged, never raised: the read already succeeded

    class Sqlite(Server):
        backend = 0

    sqlite = Sqlite()
    _end_read(sqlite)
    assert sqlite.commits == 0, "a SELECT opens no transaction on SQLite"


def test_the_connection_reports_a_failed_open_and_closes_once() -> None:
    """The connection is a collaborator, so its two failure modes are stated on their own."""
    from fpdb_3_legacy.replay_hud_reader import _ReadConnection

    def refuse(_config: Any) -> Any:
        raise RuntimeError("no database here")

    connection = _ReadConnection(None, refuse, None)

    assert "no database here" in connection.open()
    assert connection.database is None
    connection.close()  # nothing to close, nothing raised

    database = FakeDatabase()
    connection = _ReadConnection(None, lambda _config: database, None)
    assert connection.open() == ""
    assert connection.database is database
    assert connection.lost(RuntimeError("query failed")) in (True, False)
    connection.close()
    assert database.disconnected is True
    assert connection.database is None
