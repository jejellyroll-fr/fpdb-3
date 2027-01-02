"""Synthetic Full Tilt histories require a native declaration for statistics."""

import pytest

from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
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
from tests.test_stars_room_boundaries_2163 import history as stars_history
from tests.test_study_provenance_2164 import study_db


def history(number):
    return f"""FullTiltPoker Game #{number}: Table Synthetic (2 max) - $0.05/$0.10 - No Limit Hold'em - 2026/01/01 12:00:00 ET
Seat 1: Aster ($10)
Seat 2: Beryl ($10)
The button is in seat #1
Aster posts the small blind of $0.05
Beryl posts the big blind of $0.10
*** HOLE CARDS ***
Dealt to Aster [As Kc]
Aster folds
Uncalled bet of $0.05 returned to Beryl
*** SUMMARY ***
Total pot $0.10 | Rake $0
Seat 1: Aster folded before the Flop
Seat 2: Beryl collected ($0.10)
"""


def test_fulltilt_header_and_declaration(legacy_config):
    assert "Full Tilt Poker" in native_room_names()
    parser = Fulltilt(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history(1001))
    assert hand.source_provenance.source_hand_id == "1001"
    assert hand.source_provenance.reason == SourceReason.EXPLICIT
    assert not eligible_for_statistics(hand)
    for declaration in (
        SourceDeclaration("PokerStars.COM", SourceKind.NATIVE),
        SourceDeclaration("Full Tilt Poker", SourceKind.CONVERTED),
        SourceDeclaration("Full Tilt Poker", SourceKind.NATIVE, network="Other"),
        SourceDeclaration("Full Tilt Poker", SourceKind.NATIVE, id_namespace="Other"),
    ):
        parser.source_declaration = declaration
        with pytest.raises(FpdbParseError, match="Conflicting Full Tilt"):
            parser.processHand(history(1001))
    parser.source_declaration = SourceDeclaration("Full Tilt Poker", SourceKind.NATIVE)
    assert eligible_for_statistics(parser.processHand(history(1002)))
    with pytest.raises(FpdbParseError, match="Missing Full Tilt"):
        parser.processHand(history(1002).replace("FullTiltPoker Game", "Other Game"))


def test_fulltilt_manual_and_folder_import(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("Full Tilt Poker", SourceKind.NATIVE)
    try:
        for number, options in (
            (1001, {}), (1002, {"source_declaration": declaration}),
            (1003, {"folder_source_declaration": declaration}),
        ):
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(history(number), encoding="utf-8")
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
        stars = tmp_path / "stars.txt"
        stars.write_text(stars_history("PokerStars", 1001), encoding="utf-8")
        assert importer.addImportFile(
            str(stars), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        )
        assert importer.runImport()[:3] == (1, 0, 0)
        duplicate = tmp_path / "duplicate.txt"
        duplicate.write_text(history(1002), encoding="utf-8")
        assert importer.addImportFile(str(duplicate), source_declaration=declaration)
        assert importer.runImport()[:3] == (0, 1, 0)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT h.siteHandNo,s.name FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
                       "JOIN Sites s ON s.id=g.siteId ORDER BY h.siteHandNo,s.name")
        assert [(int(number), room) for number, room in cursor.fetchall()] == [
            (1001, "Full Tilt Poker"), (1001, "PokerStars.COM"), (1002, "Full Tilt Poker"), (1003, "Full Tilt Poker"),
        ]
        cursor.close()
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
