"""Missing persisted actions must not establish a duplicate."""

from fpdb_3_legacy.hand_admission import classify_hands
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history
from tests.test_study_provenance_2164 import study_db


def test_missing_incoming_actions_cannot_prove_duplicate(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False,
                        source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    complete = parser.processHand(history("PokerStars", 1001))
    incomplete = parser.processHand(history("PokerStars", 1001))
    incomplete.actions = {}
    for hands in ([complete, incomplete], [incomplete, complete]):
        accepted, duplicates, conflicts = classify_hands(hands, [])
        assert accepted == hands[:1]
        assert (duplicates, conflicts) == (0, 1)


def test_missing_actions_require_review_on_reimport(tmp_path, legacy_config, study_db):
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    try:
        first = tmp_path / "first.txt"
        first.write_text(history("PokerStars", 1001))
        assert importer.addImportFile(str(first), source_declaration=declaration)
        assert importer.runImport()[:3] == (1, 0, 0)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
        cursor.execute("SELECT COUNT(*) FROM HandsActions")
        assert cursor.fetchone()[0] > 0
        # This is a disposable database created by the study_db fixture.
        cursor.execute("DELETE FROM HandsActions")
        study_db.commit()
        cursor.close()
        second = tmp_path / "second.txt"
        second.write_text(history("PokerStars", 1001))
        assert importer.addImportFile(str(second), source_declaration=declaration)
        assert importer.runImport()[:3] == (0, 0, 1)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        assert cursor.fetchone()[0] == hand_id
        assert cursor.fetchone() is None
        cursor.close()
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
