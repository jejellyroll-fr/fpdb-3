"""Compare labelled preflop decisions with stored flags and HUD aggregates."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_stars_room_boundaries_2163 import history
from tests.test_study_provenance_2164 import study_db

__all__ = ["study_db"]


def _hands():
    folded = history("PokerStars", 7001)
    raised = history("PokerStars", 7002).replace(
        "Aster: folds\nUncalled bet ($0.05) returned to Beryl\nBeryl collected $0.10 from pot",
        "Aster: raises $0.20 to $0.30\nBeryl: folds\n"
        "Uncalled bet ($0.20) returned to Aster\nAster collected $0.20 from pot",
    ).replace("Total pot $0.10", "Total pot $0.20").replace(
        "Seat 1: Aster folded before Flop\nSeat 2: Beryl collected ($0.10)",
        "Seat 1: Aster collected ($0.20)\nSeat 2: Beryl folded before Flop",
    )
    return folded, raised


def _assert_projections(db):
    from fpdb_3_legacy.analytics_query import Query, run_decision_ids, run_query
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.player_situations import decision_contexts
    from fpdb_3_legacy.stats_preflop import rfi_total

    cursor = db.get_cursor()
    try:
        cursor.execute(
            "SELECT h.siteHandNo, p.name, hp.raiseFirstInChance, hp.raisedFirstIn "
            "FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId "
            "ORDER BY h.siteHandNo, p.name"
        )
        assert [(str(hand), name, bool(opp), bool(done)) for hand, name, opp, done in cursor.fetchall()] == [
            ("7001", "Aster", True, False), ("7001", "Beryl", False, False),
            ("7002", "Aster", True, True), ("7002", "Beryl", False, False),
        ]
        cursor.execute(
            "SELECT p.name, SUM(hc.raiseFirstInChance), SUM(hc.raisedFirstIn) FROM HudCache hc "
            "JOIN Players p ON p.id=hc.playerId GROUP BY p.name ORDER BY p.name"
        )
        assert [(name, int(opp), int(done)) for name, opp, done in cursor.fetchall()] == [
            ("Aster", 2, 1), ("Beryl", 0, 0),
        ]
        cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
        hand_ids = [row[0] for row in cursor.fetchall()]
        hand_id = hand_ids[0]
        # The Research RFI preset filters unopened preflop decisions. Compare
        # decision identities before comparing its aggregate with the HUD.
        research = Query("raise_frequency", {"street": "preflop", "pot_type": "unopened", "player": "Aster"})
        assert set(run_decision_ids(db, research)) == {(hand_ids[0], "Aster", 3), (hand_ids[1], "Aster", 3)}
        row = run_query(db, research).rows[0]
        assert (row.actions, row.opportunities) == (1, 2)
        cursor.execute("SELECT id, name FROM Players WHERE name IN ('Aster', 'Beryl')")
        players = {name: pid for pid, name in cursor.fetchall()}
        hud = db.get_stats_from_hand(hand_id, num_seats=2)
        assert (hud[players["Aster"]]["rfi_opp_0"], hud[players["Aster"]]["rfi_0"]) == (2, 1)
        assert (hud[players["Beryl"]]["rfi_opp_0"], hud[players["Beryl"]]["rfi_0"]) == (0, 0)
        assert rfi_total(hud, players["Aster"])[1] == "50.0"
        assert rfi_total(hud, players["Beryl"])[1] == "-"
        expected_actions = ((("Aster", 3, "folds"),), (("Aster", 3, "raises"), ("Beryl", 4, "folds")))
        for hid, expected in zip(hand_ids, expected_actions, strict=True):
            hand = hand_factory(hid, db.config, db)
            hand.stats.getStats(hand)
            contexts = decision_contexts(hand, hand.stats.getHandsPlayers(), hand.stats.getHandsActions())
            actions = hand.stats.getHandsActions()
            observed = tuple((c.player_id, c.action_no, actions[c.action_no]["actionType"])
                             for c in contexts if c.street == 0)
            assert observed == expected
    finally:
        cursor.close()


def _check_equal_total_mutation(db):
    cursor = db.get_cursor()
    mark = "?" if db.backend == db.SQLITE else "%s"
    try:
        cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
        first, second = [row[0] for row in cursor.fetchall()]
        cursor.execute({"?": "SELECT id FROM Players WHERE name=?", "%s": "SELECT id FROM Players WHERE name=%s"}[mark], ("Aster",))
        player = cursor.fetchone()[0]
        update = {"?": "UPDATE HandsPlayers SET raisedFirstIn=? WHERE handId=? AND playerId=?",
                  "%s": "UPDATE HandsPlayers SET raisedFirstIn=%s WHERE handId=%s AND playerId=%s"}[mark]
        cursor.execute(update, (True, first, player))
        cursor.execute(update, (False, second, player))
        cursor.execute({"?": "SELECT SUM(CASE WHEN raisedFirstIn THEN 1 ELSE 0 END) FROM HandsPlayers WHERE playerId=?",
                        "%s": "SELECT SUM(CASE WHEN raisedFirstIn THEN 1 ELSE 0 END) FROM HandsPlayers WHERE playerId=%s"}[mark],
                       (player,))
        assert cursor.fetchone()[0] == 1
        with pytest.raises(AssertionError):
            _assert_projections(db)
    finally:
        db.rollback()
        cursor.close()


def test_rfi_decisions_survive_restart_duplicate_and_cache_rebuild(study_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join(_hands()), encoding="utf-8")
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        assert importer.addImportFile(str(source), source_declaration=declaration)
        assert importer.runImport()[0] == 2
    finally:
        importer.database = None
        importer.close()
    study_db.commit()
    _assert_projections(study_db)
    restarted_db = Database(legacy_config)
    restarted = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    restarted.database.disconnect()
    restarted.database = restarted_db
    try:
        assert restarted.addImportFile(str(source), source_declaration=declaration)
        assert restarted.runImport()[:2] == (0, 2)
        _assert_projections(restarted_db)
        restarted_db.rebuild_hand_caches()
        _assert_projections(restarted_db)
        _check_equal_total_mutation(restarted_db)
        _assert_projections(restarted_db)
    finally:
        restarted.database = None
        restarted.close()
        restarted_db.disconnect()
