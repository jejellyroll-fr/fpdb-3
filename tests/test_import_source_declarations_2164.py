import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, load_hand_provenance
from tests.test_stars_room_boundaries_2163 import history


def test_file_declarations_reach_storage_without_leaking(tmp_path, importer, fresh_db):
    declarations = [SourceDeclaration("PokerStars.FR", SourceKind.NATIVE, id_namespace="stars-fr"), None]
    for index, declaration in enumerate(declarations):
        path = tmp_path / f"synthetic-{index}.txt"
        path.write_text(history("PokerStars", 1001 + index))
        assert importer.addImportFile(str(path), source_declaration=declaration)
        assert importer.runImport()[0] == 1

    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, sourceResolved FROM Hands ORDER BY siteHandNo")
    rows = cursor.fetchall()
    cursor.close()
    assert [bool(row[1]) for row in rows] == [True, False]
    first, second = [load_hand_provenance(fresh_db, row[0]) for row in rows]
    assert first.room == "PokerStars.FR" and first.id_namespace == "stars-fr"
    assert first.reason == SourceReason.DECLARED
    assert second.reason == SourceReason.COMPATIBILITY and second.room is None


def test_converted_declaration_is_refused_at_import(tmp_path, importer, fresh_db):
    path = tmp_path / "converted.txt"
    path.write_text(history("PokerStars", 1001))
    declaration = SourceDeclaration("Example", SourceKind.CONVERTED, producer="converter")
    assert importer.addImportFile(str(path), source_declaration=declaration)
    assert importer.runImport()[0] == 0
    assert importer.provenance_counts == {"conversion_requires_storage": 1}
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert cursor.fetchone() == (0,)
    cursor.close()


def test_invalid_declaration_is_not_silently_ignored(tmp_path, importer):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    with pytest.raises(TypeError, match="SourceDeclaration"):
        importer.addImportFile(str(path), source_declaration="PokerStars.FR")
