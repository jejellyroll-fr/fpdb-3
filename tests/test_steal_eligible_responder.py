"""A steal requires a legal raise and a responsive opponent (#1452)."""

from pathlib import Path

FLOP = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash" / "Bovada" / "Flop"
ALL_IN_BLIND = FLOP / "NLHE-USD-ZONE - $0.02-$0.05 - 201411.Allin.blind.txt"


def test_small_blind_facing_only_all_in_big_blind_cannot_steal(importer, fresh_db) -> None:
    importer.addBulkImportImportFileOrDir(str(ALL_IN_BLIND))
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute(
        """SELECT hp.playerId, hp.street0VPIChance, hp.street0AggrChance,
                  hp.raiseFirstInChance, hp.stealChance, hp.stealDone,
                  hp.foldSbToStealChance, hp.raiseToStealChance, hp.raiseToStealDone,
                  hp.street0OpenLimpChance, hp.cnt_gp_open_opp, hp.cnt_gp_limp
           FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
           WHERE h.siteHandNo = ? AND hp.position = ?""",
        ("2949203894", "S"),
    )
    player_id, *row = cursor.fetchone()
    expected = (1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0)
    assert tuple(row) == expected

    def hud_counters():
        return cursor.execute(
            """SELECT sum(street0AggrChance), sum(stealChance), sum(stealDone),
                      sum(foldSbToStealChance), sum(raiseToStealChance), sum(raiseToStealDone)
               FROM HudCache WHERE playerId = ?""",
            (player_id,),
        ).fetchone()

    expected_cache = (0, 0, 0, 0, 0, 0)
    assert tuple(hud_counters()) == expected_cache
    imported = cursor.execute("SELECT * FROM HudCache WHERE playerId = ?", (player_id,)).fetchall()
    fresh_db.rebuild_cache(None, None, "HudCache")
    rebuilt = cursor.execute("SELECT * FROM HudCache WHERE playerId = ?", (player_id,)).fetchall()
    assert rebuilt == imported
    assert tuple(hud_counters()) == expected_cache
