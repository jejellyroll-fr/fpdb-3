"""Compare labelled RFI opportunities with the Research event query (#1456).

These are synthetic controls. The query measures preflop decisions in an
unopened pot; it does not certify room-specific rules or historical counters.
"""

from hashlib import sha256

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from tests.helpers.declared_history import add_declared_fixture
from tests.test_decision_source_pilots_1456 import PILOTS, ROOT


@pytest.mark.parametrize("pilot", PILOTS[:2], ids=lambda p: p.variant)
@pytest.mark.parametrize("attempt", (1, 2), ids=("first-import", "independent-reimport"))
def test_research_unopened_population(pilot, attempt, importer, fresh_db, record_property):
    source = ROOT / pilot.path
    assert sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == pilot.digest
    record_property("import_attempt", attempt)
    record_property("backend", "SQLite")
    record_property("PostgreSQL", "untested")
    record_property("MySQL", "untested")
    assert add_declared_fixture(importer, source, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT hp.seatNo, p.name FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
        "JOIN Players p ON p.id=hp.playerId WHERE h.siteHandNo=?", (pilot.hand,),
    )
    names = dict(cursor.fetchall())
    assert len(names) == 6
    # The first three actors fold, the button raises, and the blinds
    # respond to that raise. Source action 6 is the first raise in both hands.
    seats = (4, 5, 6, 1) if pilot.variant == "NLHE" else (6, 1, 2, 3)
    expected = {names[seat]: (1, int(seat == seats[-1])) for seat in seats}
    query = Query(metric="frequency", filters={"street": "preflop", "pot_type": "unopened"},
                  numerator={"action_taken": "raises"}, group_by=("player",))

    def observed():
        return {row.group["player"]: (row.opportunities, row.actions) for row in run_query(fresh_db, query).rows}

    assert observed() == expected
    # A missing situation changes a single player's denominator.
    cursor.execute(
        "UPDATE HandsSituations SET potType='limped' WHERE handId="
        "(SELECT id FROM Hands WHERE siteHandNo=?) AND actionNo=3", (pilot.hand,),
    )
    try:
        assert cursor.rowcount == 1
        changed = observed()
        assert set(expected) - set(changed) == {names[seats[0]]}
        assert all(value == expected[name] for name, value in changed.items())
    finally:
        fresh_db.rollback()
