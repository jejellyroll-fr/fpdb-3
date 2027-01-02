"""Synthetic BetRivers headers do not certify native origin on their own."""

import pytest

from fpdb_3_legacy.BetRiversToFpdb import BetRivers
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, eligible_for_statistics
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from tests import test_study_provenance_2164


def history(number):
    return f"""BetRivers Poker Hand #{number}: Hold'em No Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 EST
Table ID 'Synthetic' 2-Max Seat #1 is the button
Seat 1: Aster ($10 in chips) [hero]
Seat 2: Beryl ($10 in chips)
Aster: posts small blind $0.05
Beryl: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [As Kc]
Aster: folds
Beryl collected $0.10 from pot
*** SUMMARY ***
Total pot $0.10 | Rake $0.00
"""


def test_header_and_declaration_remain_distinct(legacy_config):
    parser = BetRivers(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history(1001))
    assert hand.source_provenance.room == "BetRivers"
    assert hand.source_provenance.reason == SourceReason.EXPLICIT
    assert hand.source_provenance.source_hand_id == "1001"
    assert not eligible_for_statistics(hand)
    parser.source_declaration = SourceDeclaration("GGPoker", SourceKind.NATIVE)
    with pytest.raises(FpdbParseError, match="Conflicting BetRivers"):
        parser.processHand(history(1001))
    parser.source_declaration = SourceDeclaration("BetRivers", SourceKind.NATIVE)
    assert eligible_for_statistics(parser.processHand(history(1001)))


def test_native_preview_routes_betrivers_to_its_parser(legacy_config):
    from fpdb_3_legacy.import_origin_preview import preview_stars_origins

    declaration = SourceDeclaration("BetRivers", SourceKind.NATIVE)
    preview = preview_stars_origins(history(1001), legacy_config, declaration)
    assert preview.counts["declared"] == 1


def test_import_persists_provisional_and_declared_sources(tmp_path, legacy_config, study_db):
    from fpdb_3_legacy.hand_provenance import load_hand_provenance
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        for number, declaration in ((1001, None), (1002, SourceDeclaration("BetRivers", SourceKind.NATIVE))):
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(history(number))
            assert importer.addImportFile(str(path), source_declaration=declaration)
        assert importer.runImport()[:3] == (2, 0, 0)
        assert importer.provenance_report()["by_reason"] == {"explicit_header": 1, "declared": 1}
        cursor = study_db.get_cursor()
        cursor.execute("SELECT id,sourceResolved FROM Hands ORDER BY siteHandNo")
        rows = cursor.fetchall()
        cursor.close()
        assert [bool(resolved) for _, resolved in rows] == [False, True]
        assert [load_hand_provenance(study_db, hand_id).source_hand_id for hand_id, _ in rows] == ["1001", "1002"]
    finally:
        importer.database = None
        importer.close()


study_db = test_study_provenance_2164.study_db
