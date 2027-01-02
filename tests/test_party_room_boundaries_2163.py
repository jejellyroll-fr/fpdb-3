"""Synthetic Party-format headers must not carry a previous room forward."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, eligible_for_statistics
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
from tests import test_study_provenance_2164


def history(number, room=None):
    marker = f" ({room})" if room else ""
    return f"""***** Hand History for Game {number} *****{marker}
$0.05/$0.10 USD NL Texas Hold'em - Thursday, January 1, 12:00:00 ET 2026
Table Synthetic (Real Money) Seat 1 is the button
Seat 1: Aster ($10)
Seat 2: Beryl ($10)
Aster posts small blind $0.05
Beryl posts big blind $0.10
** Dealing down cards **
Dealt to Aster [As Kc]
Aster folds
Beryl wins $0.10
"""


def test_room_is_independent_of_previous_hand(legacy_config):
    parser = PartyPoker(legacy_config, in_path="synthetic.txt", autostart=False)
    initial = parser.sitename, parser.site_id
    for room in ("PokerBros", "PokerMaster", "PartyPoker", None):
        hand = parser.processHand(history(1001, room))
        assert hand.sitename == (room or "PartyPoker")
        assert hand.source_provenance.source_hand_id == "1001"
        assert not eligible_for_statistics(hand)
        assert (parser.sitename, parser.site_id) == initial
    with pytest.raises(FpdbParseError, match="Unsupported"):
        parser.processHand(history(1002, "Mystery"))
    assert parser.processHand(history(1003)).sitename == "PartyPoker"


def test_party_declaration_cannot_override_foreign_marker(legacy_config):
    parser = PartyPoker(legacy_config, in_path="synthetic.txt", autostart=False,
                        source_declaration=SourceDeclaration("PartyPoker", SourceKind.NATIVE))
    with pytest.raises(FpdbParseError, match="Conflicting PartyPoker"):
        parser.processHand(history(1001, "PokerBros"))
    hand = parser.processHand(history(1002))
    assert hand.source_provenance.reason == SourceReason.DECLARED
    assert eligible_for_statistics(hand)
    parser.source_declaration = SourceDeclaration("PartyPoker", SourceKind.CONVERTED)
    with pytest.raises(FpdbParseError, match="Conflicting PartyPoker"):
        parser.processHand(history(1003))


@pytest.mark.parametrize("raw", ["1111111111", "abc123456789012345"])
def test_normalized_hand_ids_retain_raw_provenance(legacy_config, raw):
    parser = PartyPoker(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history(raw))
    assert hand.source_provenance.source_hand_id == raw
    assert hand.handid != raw
    assert hand.handid == parser._normalized_hand_id(hand, raw)


def test_party_and_foreign_marker_same_number_remain_distinct(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("PartyPoker", SourceKind.NATIVE)
    try:
        foreign = tmp_path / "foreign.txt"
        foreign.write_text(history(1001, "PokerBros"), encoding="utf-8")
        native = tmp_path / "native.txt"
        native.write_text(history(1001), encoding="utf-8")
        assert importer.addImportFile(str(foreign))
        assert importer.addImportFile(str(native), source_declaration=declaration)
        assert importer.runImport()[:3] == (2, 0, 0)
        duplicate = tmp_path / "duplicate.txt"
        duplicate.write_bytes(native.read_bytes())
        assert importer.addImportFile(str(duplicate), folder_source_declaration=declaration)
        assert importer.runImport()[:3] == (0, 1, 0)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT h.siteHandNo,s.name,h.sourceResolved FROM Hands h "
                       "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId ORDER BY s.name")
        assert [(int(number), room, bool(resolved)) for number, room, resolved in cursor.fetchall()] == [
            (1001, "PartyPoker", True), (1001, "PokerBros", False),
        ]
        cursor.close()
    finally:
        importer.database = None
        importer.close()


study_db = test_study_provenance_2164.study_db
