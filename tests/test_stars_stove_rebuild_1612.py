"""Stored tournament pot layers must not suppress Stove reconstruction."""

from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

SOURCE = Path(__file__).resolve().parents[1] / "regression-test-files/tour/Stars/Flop/NLHE-9max-SC-MTT-201512.txt"


def test_stored_layers_preserve_stove_on_rebuild(tmp_path):
    source = tmp_path / "hand.txt"
    source.write_text(SOURCE.read_text(encoding="utf-8-sig").split("\n\n")[0], encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.disconnect()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(source), "PokerStars")
        assert importer.runImport()[0] == 1
    finally:
        importer.close()

    db = Database(config)
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        ((hand_id,),) = cursor.fetchall()
        cursor.execute("SELECT playerId, streetId, boardId, hiLo, rankId, value, cards FROM HandsStove")
        stored = sorted(tuple(row) for row in cursor.fetchall())
        assert len(stored) == 13

        restored = hand_factory(hand_id, config, db)
        restored.prepInsert(db)
        restored.assembleHand()
        assert len(restored.handspots) == 2
        assert sorted(tuple(row[1:8]) for row in restored.handsstove) == stored
        restored.assembleHand()
        assert sorted(tuple(row[1:8]) for row in restored.handsstove) == stored

        # A conflicting pot row must remain unavailable without suppressing Stove.
        invalid = hand_factory(hand_id, config, db)
        invalid.prepInsert(db)
        rows = list(invalid._stored_stars_pots)
        row = list(rows[0])
        row[5] += 100
        rows[0] = tuple(row)
        invalid._stored_stars_pots = tuple(rows)
        invalid.assembleHand()
        assert invalid.handspots == []
        assert sorted(tuple(row[1:8]) for row in invalid.handsstove) == stored
    finally:
        cursor.close()
        db.disconnect()
