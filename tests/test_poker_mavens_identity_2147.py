import json
import sqlite3
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.external_identity_store import ExternalIdentityConflict, ExternalIdentityStore, schema_statements
from fpdb_3_legacy.poker_mavens_identity import MavensIdentityPlanner


@pytest.fixture
def database():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript("""
        CREATE TABLE Sites (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE Gametypes (id INTEGER PRIMARY KEY, siteId INTEGER);
        CREATE TABLE TourneyTypes (id INTEGER PRIMARY KEY, siteId INTEGER);
        CREATE TABLE Hands (id INTEGER PRIMARY KEY, gametypeId INTEGER, siteHandNo BIGINT);
        CREATE TABLE Tourneys (id INTEGER PRIMARY KEY, tourneyTypeId INTEGER, siteTourneyNo BIGINT);
        INSERT INTO Gametypes VALUES (1, 155);
        INSERT INTO TourneyTypes VALUES (1, 155);
        INSERT INTO Sites VALUES (155, 'PokerMavens');
    """)
    for statement in schema_statements("sqlite"):
        connection.execute(statement)
    yield connection
    connection.close()


def _header(host="Example", tournament="0042", number="00700-02"):
    return SimpleNamespace(host=host, tournament=tournament, hand_number=number)


def _planner(connection, scope="server-a"):
    return MavensIdentityPlanner(ExternalIdentityStore(connection, "sqlite"), 155, server_scope=scope)


def test_plan_bind_and_reload_preserves_original_tokens(database):
    planner = _planner(database)
    hand, tournament = planner.plan(_header())
    assert hand.owner_id is None and tournament.owner_id is None
    assert json.loads(hand.source.token) == ["00700-02", ["server-a", "Example", "0042"]]
    assert json.loads(tournament.source.token) == ["0042", ["server-a", "Example"]]
    database.execute("INSERT INTO Hands VALUES (1, 1, ?)", (hand.number,))
    database.execute("INSERT INTO Tourneys VALUES (2, 1, ?)", (tournament.number,))
    planner.bind(hand, 1)
    planner.bind(tournament, 2)
    database.commit()
    reloaded = _planner(database).plan(_header())
    assert [item.owner_id for item in reloaded] == [1, 2]
    assert [item.number for item in reloaded] == [hand.number, tournament.number]
    assert planner.store.for_owner("hand", 1) == (hand.source,)


def test_server_host_and_tournament_are_distinct_scopes(database):
    planner = _planner(database)
    first = planner.plan(_header())
    second = planner.plan(_header(tournament="42"))
    third = planner.plan(_header(host="Other"))
    fourth = _planner(database, "server-b").plan(_header())
    assert len({pair[0].number for pair in (first, second, third, fourth)}) == 4
    assert len({pair[1].number for pair in (first, second, third, fourth)}) == 4
    assert planner.plan(_header())[0] == first[0]


def test_unbound_numeric_root_and_wrong_owner_are_refused(database):
    planner = _planner(database)
    hand, tournament = planner.plan(_header())
    database.execute("INSERT INTO Hands VALUES (1, 1, ?)", (hand.number,))
    with pytest.raises(ExternalIdentityConflict, match="disagree"):
        _planner(database).plan(_header())
    with pytest.raises(ExternalIdentityConflict, match="root"):
        planner.bind(hand, 9)
    planner.bind(hand, 1)
    database.execute("UPDATE Hands SET siteHandNo=123 WHERE id=1")
    with pytest.raises(ExternalIdentityConflict, match="disagree"):
        _planner(database).plan(_header())
    assert tournament.owner_id is None


def test_projection_collision_is_refused_before_writing(database, monkeypatch):
    monkeypatch.setattr("fpdb_3_legacy.poker_mavens_identity._legacy_number", lambda _identity: 123)
    planner = _planner(database)
    planner.plan(_header())
    with pytest.raises(ExternalIdentityConflict, match="collision"):
        planner.plan(_header(number="701-1"))
    assert database.execute("SELECT COUNT(*) FROM Hands").fetchone() == (0,)


def test_missing_scope_or_tournament_is_refused(database):
    with pytest.raises(ValueError, match="server scope"):
        _planner(database, "").plan(_header())
    with pytest.raises(ValueError, match="tournament"):
        _planner(database).plan(_header(tournament=None))


def test_wrong_site_registration_is_refused(database):
    database.execute("UPDATE Sites SET name='Other' WHERE id=155")
    with pytest.raises(ExternalIdentityConflict, match="registration"):
        _planner(database)


def test_long_host_is_preserved_in_source_token(database):
    host = "a" * 240 + ".example"
    planner = _planner(database)
    hand, tournament = planner.plan(_header(host=host))
    assert len(hand.source.scope.encode()) == 64
    assert json.loads(hand.source.token) == ["00700-02", ["server-a", host, "0042"]]
    assert json.loads(tournament.source.token) == ["0042", ["server-a", host]]
    database.execute("INSERT INTO Hands VALUES (1, 1, ?)", (hand.number,))
    planner.bind(hand, 1)
    assert planner.plan(_header(host=host))[0].owner_id == 1
