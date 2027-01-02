"""Unbranded WPN histories require a room declaration for canonical identity."""

import pytest

from fpdb_3_legacy.hand_provenance import (
    SourceDeclaration,
    SourceKind,
    SourceReason,
    eligible_for_statistics,
    load_hand_provenance,
)
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.WinningToFpdb import Winning
from tests import test_study_provenance_2164 as _fixture_module

study_db = _fixture_module.study_db


def history(number):
    return f"""Hand #{number} - Holdem (No Limit) - $0.02/$0.04 - 2026/01/01 12:00:00 UTC
Sample 6-max Seat #1 is the button
Seat 1: Alpha ($10.00)
Seat 2: Gamma ($10.00)
Seat 3: Beta ($10.00)
Gamma posts the small blind $0.02
Beta posts the big blind $0.04
*** HOLE CARDS ***
Alpha raises $0.08 to $0.12
Gamma folds
Beta folds
Uncalled bet ($0.08) returned to Alpha
Alpha collected $0.10 from main pot
*** SUMMARY ***
Total pot $0.10 | Rake $0.00
Seat 1: Alpha did not show and won $0.10
Seat 2: Gamma (small blind) folded on the Pre-Flop
Seat 3: Beta (big blind) folded on the Pre-Flop
"""


def test_unbranded_header_and_declarations(legacy_config):
    parser = Winning(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history(1001))
    assert hand.source_provenance.reason == SourceReason.COMPATIBILITY
    assert hand.source_provenance.room is None
    assert not eligible_for_statistics(hand)
    for room, site_id in (("ACR Poker", 116), ("BlackChipPoker", 117)):
        parser.source_declaration = SourceDeclaration(room, SourceKind.NATIVE)
        hand = parser.processHand(history(1001))
        assert (hand.sitename, hand.siteId) == (room, site_id)
        assert hand.source_provenance.source_hand_id == "1001"
        assert eligible_for_statistics(hand)
        assert parser.sitename == "WinningPoker"
    parser.source_declaration = SourceDeclaration("ACR Poker", SourceKind.CONVERTED)
    with pytest.raises(FpdbParseError, match="Conflicting"):
        parser.processHand(history(1001))
    assert parser.sitename == "WinningPoker"


def test_wpn_room_collision_and_restart(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        for index, room in enumerate(("ACR Poker", "BlackChipPoker")):
            path = tmp_path / f"synthetic-{index}.txt"
            path.write_text(history(1001))
            declaration = SourceDeclaration(room, SourceKind.NATIVE)
            assert importer.addImportFile(str(path), folder_source_declaration=declaration)
        assert importer.runImport()[:3] == (2, 0, 0)
        cursor = study_db.get_cursor()
        cursor.execute(
            "SELECT h.id,s.name FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
            "JOIN Sites s ON s.id=g.siteId ORDER BY s.name"
        )
        rows = cursor.fetchall()
        cursor.close()
        assert [room for _, room in rows] == ["ACR Poker", "BlackChipPoker"]
        assert [load_hand_provenance(study_db, hand_id).room for hand_id, _ in rows] == [
            "ACR Poker", "BlackChipPoker"
        ]
    finally:
        importer.database = None
        importer.close()
