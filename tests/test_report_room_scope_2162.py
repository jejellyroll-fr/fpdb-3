"""Report player selections must retain the room of synthetic imported hands."""

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_stars_room_boundaries_2163 import history
from tests.test_study_provenance_2164 import study_db


def test_report_aliases_do_not_borrow_homonyms_from_other_rooms(study_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        for site, opponent in (("PokerStars.FR", "Beryl"), ("PokerStars.COM", "Cedar")):
            path = tmp_path / f"{site}.txt"
            path.write_text(history("PokerStars", 1001).replace("Beryl", opponent), encoding="utf-8")
            assert importer.addImportFile(str(path), source_declaration=SourceDeclaration(site, SourceKind.NATIVE))
            assert importer.runImport()[0] == 1

        cursor = study_db.get_cursor()
        try:
            cursor.execute(
                "SELECT s.name, p.name, p.id FROM Players p JOIN Sites s ON s.id=p.siteId "
                "WHERE s.name IN ('PokerStars.FR', 'PokerStars.COM')"
            )
            ids = {(site, name): player_id for site, name, player_id in cursor.fetchall()}
            assert len(ids) == 4
            assert study_db.get_selected_player_ids("PokerStars.FR", "Aster") == [ids["PokerStars.FR", "Aster"]]
            assert study_db.get_selected_player_ids("PokerStars.COM", "Aster") == [ids["PokerStars.COM", "Aster"]]
            assert study_db.get_selected_player_ids("Winamax", "Cedar") == []
            # A generic room link can still resolve a regional account.
            assert study_db.get_selected_player_ids("PokerStars", "Beryl") == [ids["PokerStars.FR", "Beryl"]]
        finally:
            cursor.close()
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
