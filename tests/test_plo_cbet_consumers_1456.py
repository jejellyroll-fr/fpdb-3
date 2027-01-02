"""PLO4 direct C-bet responses agree by player across persisted consumers."""

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.test_study_provenance_2164 import study_db
from tests.test_wave2_cbet import _multiway_hand


@pytest.mark.parametrize("response", ["raise", "call"])
def test_plo_cbet_response_after_rebuild(study_db, legacy_config, tmp_path, response):
    history = _multiway_hand(response).replace("Hold'em No Limit", "Omaha Pot Limit")
    history = history.replace("Dealt to Big [4c 8h]", "Dealt to Big [4c 8h 5d 6d]")
    history = history.replace("[Ah Ad]", "[Ah Ad 4h 5h]")
    path = tmp_path / "synthetic.txt"
    path.write_text(history, encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        assert importer.addImportFile(
            str(path), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        )
        assert importer.runImport()[:3] == (1, 0, 0)
        cursor = study_db.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands")
            (hand_id,) = cursor.fetchone()
            cursor.execute("SELECT id,name FROM Players")
            players = dict(cursor.fetchall())
            expected = {"Co": (0, 0), "Btn": (0, 0), "Small": (1, 0),
                        "Big": (1, 1) if response == "call" else (0, 0)}

            def verify():
                cursor.execute(
                    "SELECT p.name,hp.foldToStreet1CBChance,hp.foldToStreet1CBDone FROM HandsPlayers hp "
                    "JOIN Players p ON p.id=hp.playerId"
                )
                assert {name: (int(chance), int(done)) for name, chance, done in cursor.fetchall()} == expected
                query = Query("fold_frequency", {"street": "flop", "situation": "facing_cbet"},
                              group_by=("player",))
                research = {row.group["player"]: (row.opportunities, row.actions) for row in run_query(study_db, query).rows}
                hud = study_db.get_stats_from_hand(hand_id)
                for player_id, name in players.items():
                    assert research.get(name, (0, 0)) == expected[name]
                    assert (hud[player_id]["f_cb_opp_1"], hud[player_id]["f_cb_1"]) == expected[name]

            verify()
            study_db.rebuild_cache(None, None, "HudCache")
            verify()
            cursor.execute(
                "SELECT p.name,hc.foldToStreet1CBChance,hc.foldToStreet1CBDone FROM HudCache hc "
                "JOIN Players p ON p.id=hc.playerId"
            )
            assert {name: (int(chance), int(done)) for name, chance, done in cursor.fetchall()} == expected
        finally:
            cursor.close()
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
