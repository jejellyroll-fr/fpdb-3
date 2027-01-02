"""Synthetic Unibet headers distinguish named and generic formats."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, eligible_for_statistics
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.UnibetToFpdb import Unibet
from tests.test_study_provenance_2164 import study_db


def history(number, *, named=True):
    header = (f"Unibet Hand #{number} - 0.05/0.10 - Pot Limit Omaha - UTC 12:00:00 2026/01/01\n"
              'Table "Synthetic" 2-max' if named else
              f"Game #{number}: Table €1 NL - 0.05/0.10 - No Limit Hold'Em Banzai - 12:00:00 2026/01/01")
    cards = "As Kc Qd Jh" if named else "As Kc"
    text = f"""{header}
Seat 1: Aster ($10)
Seat 2: Beryl ($10)
Aster has the button
Aster posts small blind $0.05
Beryl posts big blind $0.10
*** Hole cards ***
Dealt to Aster [{cards}]
Aster folds
Uncalled bet returned to Beryl: $0.05
Beryl wins $0.10
*** Summary ***
Total pot $0.10 | Rake $0
"""
    return text if named else text.replace("$", "€")


def test_named_and_generic_headers_require_declaration(legacy_config):
    parser = Unibet(legacy_config, in_path="synthetic.txt", autostart=False)
    named = parser.processHand(history(1001))
    generic = parser.processHand(history(1002, named=False))
    assert named.source_provenance.room == "Unibet"
    assert named.source_provenance.reason == SourceReason.EXPLICIT
    assert generic.source_provenance.room is None
    assert generic.source_provenance.reason == SourceReason.COMPATIBILITY
    assert not eligible_for_statistics(named) and not eligible_for_statistics(generic)
    parser.source_declaration = SourceDeclaration("Unibet", SourceKind.NATIVE)
    assert eligible_for_statistics(parser.processHand(history(1003, named=False)))
    parser.source_declaration = SourceDeclaration("Other", SourceKind.NATIVE)
    with pytest.raises(FpdbParseError, match="Conflicting Unibet"):
        parser.processHand(history(1004))


def test_unibet_manual_and_folder_import(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("Unibet", SourceKind.NATIVE)
    try:
        for number, options in ((1001, {}), (1002, {"source_declaration": declaration}),
                                (1003, {"folder_source_declaration": declaration})):
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(history(number), encoding="utf-8")
            assert importer.addImportFile(str(path), **options)
        assert importer.runImport()[:3] == (3, 0, 0)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT sourceResolved FROM Hands ORDER BY siteHandNo")
        assert [bool(row[0]) for row in cursor.fetchall()] == [False, True, True]
        cursor.close()
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
