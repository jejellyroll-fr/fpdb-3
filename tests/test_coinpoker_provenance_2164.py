"""Synthetic CoinPoker headers retain their source decision after import."""

import pytest

from fpdb_3_legacy.CoinPokerToFpdb import CoinPoker
from fpdb_3_legacy.hand_provenance import (
    SourceDeclaration,
    SourceKind,
    SourceReason,
    eligible_for_statistics,
    load_hand_provenance,
    native_room_names,
)
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from tests.test_study_provenance_2164 import study_db


def history(number):
    return f"""CoinPoker Hand #{number}: Hold'em No Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 UTC
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Aster ($10 in chips)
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


def test_coinpoker_declarations_match_room(legacy_config):
    assert "CoinPoker" in native_room_names()
    parser = CoinPoker(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history(1001))
    assert hand.source_provenance.room == "CoinPoker"
    assert hand.source_provenance.reason == SourceReason.EXPLICIT
    assert hand.source_provenance.source_hand_id == "1001"
    assert not eligible_for_statistics(hand)
    for declaration in (
        SourceDeclaration("BetRivers", SourceKind.NATIVE),
        SourceDeclaration("CoinPoker", SourceKind.CONVERTED),
        SourceDeclaration("CoinPoker", SourceKind.NATIVE, network="Other"),
    ):
        parser.source_declaration = declaration
        with pytest.raises(FpdbParseError, match="Conflicting CoinPoker"):
            parser.processHand(history(1001))
    parser.source_declaration = SourceDeclaration("CoinPoker", SourceKind.NATIVE)
    assert eligible_for_statistics(parser.processHand(history(1001)))


@pytest.mark.parametrize("table_header", [False, True])
def test_tournament_headers_keep_hand_identity(legacy_config, table_header):
    text = history(2001)
    if table_header:
        text = text.replace("Table 'Synthetic' 2-max", "Tournament 'Synthetic' '3001' 2-max")
    else:
        text = text.replace(
            "Hold'em No Limit ($0.05/$0.10 USD)",
            "Tournament #3001, $5+$0.50 Synthetic Hold'em No Limit - Level (0.05/0.10)",
        )
    parser = CoinPoker(legacy_config, in_path="synthetic.txt", autostart=False,
                       source_declaration=SourceDeclaration("CoinPoker", SourceKind.NATIVE))
    hand = parser.processHand(text)
    assert hand.tourNo == "3001"
    assert hand.source_provenance.source_hand_id == "2001"
    assert hand.source_provenance.resolved


def test_coinpoker_folder_and_manual_import(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("CoinPoker", SourceKind.NATIVE)
    try:
        for number, options in (
            (1001, {}),
            (1002, {"source_declaration": declaration}),
            (1003, {"folder_source_declaration": declaration}),
        ):
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(history(number))
            assert importer.addImportFile(str(path), **options)
        assert importer.runImport()[:3] == (3, 0, 0)
        assert importer.provenance_report()["by_reason"] == {"explicit_header": 1, "declared": 2}
        cursor = study_db.get_cursor()
        cursor.execute("SELECT id,sourceResolved FROM Hands ORDER BY siteHandNo")
        rows = cursor.fetchall()
        cursor.close()
        assert [bool(resolved) for _, resolved in rows] == [False, True, True]
        assert [load_hand_provenance(study_db, hand_id).source_hand_id for hand_id, _ in rows] == [
            "1001", "1002", "1003",
        ]
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
