"""Synthetic BetOnline network headers must route independently per hand."""

import pytest

from fpdb_3_legacy.BetOnlineToFpdb import BetOnline
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, load_hand_provenance
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from tests import test_study_provenance_2164


def history(room, number):
    return f"""{room} Game #{number}: Hold'em No Limit ($0.05/$0.10) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max (Real Money) Seat #1 is the button
Seat 1: Aster ($10 in chips)
Seat 2: Beryl ($10 in chips)
Aster: posts small blind $0.05
Beryl: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [As Kc]
Aster: calls $0.05
Beryl: checks
*** FLOP *** [2s 3d 4c]
Aster: folds
Board [2s 3d 4c]
Seat 2: Beryl collected ($0.20)
Total pot 0.20 | Rake 0.00
"""


def test_per_hand_routing_and_refusal(legacy_config):
    parser = BetOnline(legacy_config, in_path="synthetic.txt", autostart=False)
    original = parser.sitename, parser.site_id, parser.skin
    for room, site_id in (("BetOnline Poker", 103), ("Tiger Gaming", 105), ("BetOnline Poker", 103)):
        hand = parser.processHand(history(room, 1001))
        assert (hand.sitename, hand.siteId) == (room, site_id)
        assert hand.source_provenance.room == room
        assert hand.source_provenance.source_hand_id == "1001"
        assert hand.source_provenance.reason == SourceReason.EXPLICIT
        assert (parser.sitename, parser.site_id, parser.skin) == original
    with pytest.raises(FpdbParseError, match="Unsupported"):
        parser.processHand(history("PayNoRake", 1002))
    parser.source_declaration = SourceDeclaration("Tiger Gaming", SourceKind.NATIVE)
    with pytest.raises(FpdbParseError, match="Conflicting"):
        parser.processHand(history("BetOnline Poker", 1003))
    assert (parser.sitename, parser.site_id, parser.skin) == original
    parser.source_declaration = None
    with pytest.raises(FpdbParseError):
        parser.processHand(history("Tiger Gaming", 1004).split("*** HOLE CARDS ***")[0])
    assert (parser.sitename, parser.site_id, parser.skin) == original
    assert parser.processHand(history("BetOnline Poker", 1005)).siteId == 103


def test_routed_ids_without_configured_site_entries():
    config = Config(file="fpdb_3_legacy/HUD_config.xml.example")
    config.set_site_ids({})
    parser = BetOnline(config, in_path="synthetic.txt", autostart=False)
    for room, site_id in (("BetOnline Poker", 103), ("Tiger Gaming", 105)):
        hand = parser.processHand(history(room, 1001))
        assert (hand.sitename, hand.siteId) == (room, site_id)


def test_import_mixed_rooms_and_declarations(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        for room, number, options in (
            ("BetOnline Poker", 1001, {}),
            ("Tiger Gaming", 1002, {"source_declaration": SourceDeclaration("Tiger Gaming", SourceKind.NATIVE)}),
            ("BetOnline Poker", 1003, {
                "folder_source_declaration": SourceDeclaration("BetOnline Poker", SourceKind.NATIVE)
            }),
        ):
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(history(room, number))
            assert importer.addImportFile(str(path), **options)
        mixed = tmp_path / "synthetic-mixed.txt"
        mixed.write_text(history("Tiger Gaming", 1004) + "\n\n" + history("BetOnline Poker", 1005))
        assert importer.addImportFile(str(mixed))
        assert importer.runImport()[:3] == (5, 0, 0)
        cursor = study_db.get_cursor()
        cursor.execute(
            "SELECT h.id,s.name,h.sourceResolved FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
            "JOIN Sites s ON s.id=g.siteId ORDER BY h.siteHandNo"
        )
        rows = cursor.fetchall()
        cursor.close()
        assert [(room, bool(resolved)) for _, room, resolved in rows] == [
            ("BetOnline Poker", False), ("Tiger Gaming", True), ("BetOnline Poker", True),
            ("Tiger Gaming", False), ("BetOnline Poker", False)
        ]
        assert [load_hand_provenance(study_db, hand_id).source_hand_id for hand_id, _, _ in rows] == [
            "1001", "1002", "1003", "1004", "1005"
        ]
    finally:
        importer.database = None
        importer.close()


study_db = test_study_provenance_2164.study_db
