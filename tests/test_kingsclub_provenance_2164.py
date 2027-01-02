"""Synthetic KingsClub-format IDs need an explicit native declaration."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, eligible_for_statistics
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from tests.test_study_provenance_2164 import study_db


def history(number):
    return f"""#{number}: No Limit Holdem - 0.05/0.10
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Aster ($10)
Seat 2: Beryl ($10)
Aster: posts the small blind $0.05
Beryl: posts the big blind $0.10
*** HOLE CARDS ***
Dealt to Aster: [As Kc]
Aster folds
Beryl wins (0.10) from pot
*** SUMMARY ***
Total pot 0.10 | Rake 0
"""


def test_generic_header_requires_native_declaration(legacy_config):
    parser = KingsClub(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history(1001))
    assert hand.source_provenance.room is None
    assert hand.source_provenance.reason == SourceReason.COMPATIBILITY
    assert hand.source_provenance.source_hand_id == "1001"
    assert not eligible_for_statistics(hand)
    parser.source_declaration = SourceDeclaration("KingsClub", SourceKind.NATIVE)
    assert eligible_for_statistics(parser.processHand(history(1002)))
    parser.source_declaration = SourceDeclaration("Other", SourceKind.NATIVE)
    with pytest.raises(FpdbParseError, match="Conflicting KingsClub"):
        parser.processHand(history(1003))


def test_kingsclub_manual_and_folder_import(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("KingsClub", SourceKind.NATIVE)
    try:
        for number, options in ((1001, {}), (1002, {"source_declaration": declaration}),
                                (1003, {"folder_source_declaration": declaration})):
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(history(number), encoding="utf-8")
            assert importer.addImportFile(str(path), **options)
        assert importer.runImport()[:3] == (3, 0, 0)
        duplicate = tmp_path / "duplicate.txt"
        duplicate.write_bytes((tmp_path / "synthetic-1002.txt").read_bytes())
        assert importer.addImportFile(str(duplicate), source_declaration=declaration)
        assert importer.runImport()[:3] == (0, 1, 0)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT sourceResolved FROM Hands ORDER BY siteHandNo")
        assert [bool(row[0]) for row in cursor.fetchall()] == [False, True, True]
        cursor.close()
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
