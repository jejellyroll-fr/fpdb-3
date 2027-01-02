"""Reopened WPN and BetOnline decisions agree across Study, reports and HUD."""

from fpdb_3_legacy.analytics_query import Query, run_decision_ids, run_hand_ids, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, load_hand_provenance
from fpdb_3_legacy.Importer import Importer
from tests import test_study_provenance_2164 as _fixture_module
from tests.test_betonline_identity_2165 import history as betonline_history
from tests.test_wpn_provenance_2164 import history as wpn_history

study_db = _fixture_module.study_db


def test_reopened_room_decisions_filter_all_consumers(study_db, legacy_config, tmp_path, monkeypatch):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        samples = (
            (wpn_history(1001), None),
            (wpn_history(1002), "ACR Poker"),
            (betonline_history("Tiger Gaming", 1003), None),
            (betonline_history("BetOnline Poker", 1004), "BetOnline Poker"),
        )
        for index, (text, room) in enumerate(samples):
            path = tmp_path / f"synthetic-{index}.txt"
            path.write_text(text, encoding="utf-8")
            declaration = SourceDeclaration(room, SourceKind.NATIVE) if room else None
            assert importer.addImportFile(str(path), source_declaration=declaration)
        assert importer.runImport()[:3] == (4, 0, 0)
    finally:
        importer.database = None
        importer.close()
    study_db.disconnect()
    reopened = Database(legacy_config)
    try:
        cursor = reopened.get_cursor()
        try:
            cursor.execute("SELECT id,sourceResolved FROM Hands ORDER BY siteHandNo")
            rows = list(cursor.fetchall())
            assert [bool(resolved) for _, resolved in rows] == [False, True, False, True]
            assert [load_hand_provenance(reopened, hand_id).resolved for hand_id, _ in rows] == [
                False, True, False, True,
            ]
            eligible = sorted((rows[1][0], rows[3][0]))
            query = Query("opportunities")
            assert run_hand_ids(reopened, query) == eligible
            assert {row[0] for row in run_decision_ids(reopened, query)} == set(eligible)
            assert run_hand_ids(reopened, Query("opportunities", {"site": "Tiger Gaming"})) == []
            assert run_hand_ids(reopened, Query("opportunities", {"site": "ACR Poker"})) == [rows[1][0]]
            cursor.execute(
                "SELECT s.name,p.name,SUM(hp.totalProfit) FROM HandsPlayers hp "
                "JOIN Hands h ON h.id=hp.handId JOIN Gametypes g ON g.id=h.gametypeId "
                "JOIN Sites s ON s.id=g.siteId JOIN Players p ON p.id=hp.playerId "
                "WHERE h.sourceResolved=TRUE GROUP BY s.name,p.name"
            )
            expected = {(site, player): profit for site, player, profit in cursor.fetchall()}
            money = run_query(reopened, Query("total_profit", group_by=("site", "player")))
            assert {(row.group["site"], row.group["player"]): row.value for row in money.rows} == expected
            reopened.rebuild_hand_caches()
            cursor.execute(
                "SELECT DISTINCT s.name FROM HudCache hc JOIN Gametypes g ON g.id=hc.gametypeId "
                "JOIN Sites s ON s.id=g.siteId ORDER BY s.name"
            )
            # WPN HUD statistics additionally require a configured hero.
            assert [row[0] for row in cursor.fetchall()] == ["BetOnline Poker"]
            cursor.execute(
                "SELECT hp.playerId FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
                "WHERE hp.handId=? AND p.name=?", (rows[1][0], "Alpha")
            )
            (hero_id,) = cursor.fetchone()
            monkeypatch.setattr(reopened, "hero_hands_only_user_ids", lambda: [hero_id])
            reopened.rebuild_hand_caches()
            cursor.execute(
                "SELECT DISTINCT s.name FROM HudCache hc JOIN Gametypes g ON g.id=hc.gametypeId "
                "JOIN Sites s ON s.id=g.siteId ORDER BY s.name"
            )
            assert [row[0] for row in cursor.fetchall()] == ["ACR Poker", "BetOnline Poker"]
            assert run_hand_ids(reopened, query) == eligible
        finally:
            cursor.close()
    finally:
        reopened.disconnect()
