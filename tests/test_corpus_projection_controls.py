"""Negative controls for the corpus invariant SQL extraction path."""

import sqlite3

from tools.corpus import run
from tools.corpus.invariants import Invariant, validate_rows


def test_swapped_sql_expressions_are_detected_after_extraction() -> None:
    db = sqlite3.connect(":memory:")
    columns = run.HANDSPLAYER_INVARIANT_PROJECTION
    db.execute(
        "CREATE TABLE HandsPlayers ("
        "playerId INTEGER, handId INTEGER, cnt_gp_limp INTEGER, cnt_gp_open_opp INTEGER, "
        "raiseFirstInChance INTEGER, raisedFirstIn INTEGER, stealChance INTEGER, stealDone INTEGER, "
        "street0Aggr INTEGER, street0AggrChance INTEGER, street0OpenLimp INTEGER, "
        "street0OpenLimpChance INTEGER, street0VPI INTEGER, street0VPIChance INTEGER, "
        "street0_3BChance INTEGER, street0_3BDone INTEGER, street0_4BChance INTEGER, "
        "street0_4BDone INTEGER, street0_SqueezeChance INTEGER, street0_SqueezeDone INTEGER)"
    )
    db.execute("CREATE TABLE Hands (id INTEGER, gametypeId INTEGER)")
    db.execute("CREATE TABLE Gametypes (id INTEGER, siteId INTEGER)")
    db.execute("INSERT INTO Hands VALUES (29, 4)")
    db.execute("INSERT INTO Gametypes VALUES (4, 3)")
    values = {column: 0 for column in columns}
    values["cnt_gp_limp"] = 1
    values["street0OpenLimpChance"] = 4
    db.execute(
        "INSERT INTO HandsPlayers (playerId, handId, cnt_gp_limp, cnt_gp_open_opp, raiseFirstInChance, "
        "raisedFirstIn, stealChance, stealDone, street0Aggr, street0AggrChance, street0OpenLimp, "
        "street0OpenLimpChance, street0VPI, street0VPIChance, street0_3BChance, street0_3BDone, "
        "street0_4BChance, street0_4BDone, street0_SqueezeChance, street0_SqueezeDone) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (17, 29, *(values[column] for column in columns)),
    )

    class SwappedCursor:
        """Keep result aliases fixed while swapping two selected SQL expressions."""

        def __init__(self, cursor):
            self.cursor = cursor

        def execute(self, query):
            done = "hp.cnt_gp_limp AS cnt_gp_limp"
            eligible = "hp.street0OpenLimpChance AS street0OpenLimpChance"
            query = query.replace(done, "hp.street0OpenLimpChance AS cnt_gp_limp")
            query = query.replace(eligible, "hp.cnt_gp_limp AS street0OpenLimpChance")
            self.cursor.execute(query)

        @property
        def description(self):
            return self.cursor.description

        def fetchall(self):
            return self.cursor.fetchall()

    [row] = run._fetch_handsplayer_invariant_rows(SwappedCursor(db.cursor()))
    findings = validate_rows((row,), (Invariant("gp_limp", "cnt_gp_limp", "street0OpenLimpChance"),))
    assert [(finding.invariant, finding.reason) for finding in findings] == [("gp_limp", "done_exceeds_eligible")]
