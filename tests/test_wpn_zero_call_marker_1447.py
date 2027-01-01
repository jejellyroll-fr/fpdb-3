"""A disconnected WPN all-in marker is not a voluntary zero-chip call."""

import pytest
from test_wpn_disconnect_1747 import SOURCE

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config


@pytest.mark.parametrize("debit", [0, 40], ids=["marker-only", "proven-call"])
def test_disconnected_wpn_call_counts_survive_import_and_rebuild(tmp_path, debit):
    source = SOURCE.read_text(encoding="utf-8")
    assert "Player Player0 is disconnected and ALL IN." in source
    assert "Player Player0 allin\n" in source
    assert "Player Player0 calls" not in source.split("*** FLOP ***", 1)[1]
    if debit:
        source = source.replace("Pot: 477.", "Pot: 517.").replace(
            "Bets: 80. Collects: 198.50. Wins: 118.50.",
            "Bets: 120. Collects: 238.50. Wins: 118.50.",
        )
    path = tmp_path / "HH20161002 G741631166.txt"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()

    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "WinningPoker")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()

    db = Database(config)
    try:
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            cursor = db.get_cursor()
            try:
                cursor.execute(
                    "SELECT p.name, hp.street1Calls FROM HandsPlayers hp "
                    "JOIN Players p ON p.id=hp.playerId WHERE p.name IN ('Player0', 'Player4')"
                )
                assert dict(cursor.fetchall()) == {"Player0": int(bool(debit)), "Player4": 1}
                cursor.execute(
                    "SELECT p.name, hc.street1Calls FROM HudCache hc "
                    "JOIN Players p ON p.id=hc.playerId WHERE p.name IN ('Player0', 'Player4')"
                )
                assert dict(cursor.fetchall()) == {"Player0": int(bool(debit)), "Player4": 1}
                cursor.execute(
                    "SELECT a.amount, a.allIn FROM HandsActions a JOIN Players p ON p.id=a.playerId "
                    "WHERE p.name='Player0' AND a.street=1 AND a.actionId=6"
                )
                assert cursor.fetchall() == [(debit * 100, 1)]
                cursor.execute("SELECT id FROM Hands")
                [(hand_id,)] = cursor.fetchall()
                restored = hand_factory(hand_id, config, db)
                assert restored is not None
                restored.assembleHand()
                stats = DerivedStats()
                stats.getStats(restored)
                assert stats.handsplayers["Player0"]["street1Calls"] == int(bool(debit))
                assert stats.handsplayers["Player4"]["street1Calls"] == 1
            finally:
                cursor.close()
    finally:
        db.close_connection()
