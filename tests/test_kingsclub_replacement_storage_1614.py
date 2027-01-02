"""Keep explicit KingsClub draw evidence through a disposable SQL reload."""

from fpdb_3_legacy.Hand import hand_factory
from tests.test_kingsclub_archie_2213 import history


def test_kingsclub_explicit_draw_survives_reload(tmp_path, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(history(), encoding="utf-8")
    assert importer.addImportFile(str(source), "KingsClub")
    assert importer.runImport()[:2] == (1, 0)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, fresh_db.config, fresh_db)
    assert hand.drawReplacementEvidence["DRAWONE", "Alpha"] == ("5s", "7c")
    assert ("DRAWONE", "Beta") not in hand.drawReplacementEvidence
    assert ("DRAWTWO", "Beta") not in hand.drawReplacementEvidence
    importer.clearFileList()
    assert importer.addImportFile(str(source), "KingsClub")
    assert importer.runImport()[:2] == (0, 1)
    fresh_db.rebuild_cache(None, None, "HudCache")
    restored = hand_factory(hand_id, fresh_db.config, fresh_db)
    assert restored.drawReplacementEvidence == hand.drawReplacementEvidence
