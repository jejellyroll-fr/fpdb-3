"""Verify the Stud fourth-street source pilot in Research (#1456).

The synthetic source has Player3 bet $1, followed by two $1 calls.
The preceding bet has no amount to call and is outside this population.
This price-based query is not a room-specific legal-raise certification.
"""

from hashlib import sha256

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from tests.helpers.declared_history import add_declared_fixture
from tests.test_decision_source_pilots_1456 import PILOTS, ROOT


@pytest.mark.parametrize("attempt", (1, 2), ids=("first-import", "independent-reimport"))
def test_stud_fourth_street_research(attempt, importer, fresh_db, record_property):
    pilot = PILOTS[2]
    source = ROOT / pilot.path
    assert sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == pilot.digest
    assert add_declared_fixture(importer, source, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] == 1
    record_property("import_attempt", attempt)
    record_property("backend", "SQLite")
    record_property("PostgreSQL", "untested")
    record_property("MySQL", "untested")
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT a.actionNo, p.name, a.actionType, a.toCall FROM HandsActions a "
        "JOIN Players p ON p.id=a.playerId WHERE a.street=1 ORDER BY a.actionNo"
    )
    assert cursor.fetchall() == [(7, "Player3", "bets", 0), (8, "Player1", "calls", 100),
                                 (9, "Player2", "calls", 100)]
    cursor.execute(
        "SELECT streetName, actionNo, toCall FROM HandsSituations WHERE street=1 ORDER BY actionNo"
    )
    assert cursor.fetchall() == [("fourth", 7, 0), ("fourth", 8, 100), ("fourth", 9, 100)]
    query = Query(metric="frequency", filters={"street": "fourth", "to_call": (100, 100)},
                  numerator={"action_taken": "calls"}, group_by=("player",))

    def observed():
        return {row.group["player"]: (row.opportunities, row.actions) for row in run_query(fresh_db, query).rows}

    assert observed() == {"Player1": (1, 1), "Player2": (1, 1)}
    cursor.execute("UPDATE HandsActions SET toCall=0 WHERE street=1 AND actionNo=8")
    try:
        assert cursor.rowcount == 1
        assert observed() == {"Player2": (1, 1)}
    finally:
        fresh_db.rollback()
