"""PokerTracker format alone cannot verify the original room."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceKind, SourceReason, eligible_for_statistics, load_hand_provenance
from fpdb_3_legacy.PokerTrackerToFpdb import PokerTracker
from tests.test_study_provenance_2164 import study_db


def history():
    return """GAME #12345678-9 Holdem NL ($0.05/$0.10 USD) 2026-01-01-12:00:00
Table Synthetic, Seats 2
Seat 1: Aster ($10 in chips) DEALER
Seat 2: Beryl ($10 in chips)
The button is in seat #1
Aster: posts the small blind $0.05
Beryl: posts the big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [As Kc]
Aster: folds
Beryl: collects $0.10 from pot
"""


def test_export_is_not_treated_as_verified_native(legacy_config):
    parser = PokerTracker(legacy_config, in_path="synthetic.txt", autostart=False, sitename="SyntheticSkin")
    hand = parser.processHand(history())
    assert hand.sitename == "iPoker"
    assert hand.siteId == 14
    decision = hand.source_provenance
    assert decision.room is None
    assert decision.network == "iPoker"
    assert decision.producer == "PokerTracker"
    assert decision.kind == SourceKind.CONVERTED
    assert decision.reason == SourceReason.EXPLICIT
    assert decision.source_hand_id == "12345678-9"
    assert not eligible_for_statistics(hand)


def test_export_provenance_survives_storage(tmp_path, legacy_config, study_db):
    from fpdb_3_legacy.Importer import Importer

    path = tmp_path / "synthetic.txt"
    path.write_text(history().replace("12345678-9", "123456789"))
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        assert importer.addImportFile(str(path))
        assert importer.runImport()[:3] == (1, 0, 0)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT id, sourceResolved FROM Hands")
        (hand_id, resolved), = cursor.fetchall()
        cursor.close()
        assert not resolved
        decision = load_hand_provenance(study_db, hand_id)
        assert (decision.room, decision.network, decision.producer, decision.source_hand_id) == (
            None, "iPoker", "PokerTracker", "123456789",
        )
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']


@pytest.mark.parametrize("converted_first", [False, True])
def test_converted_and_native_ids_do_not_reserve_each_other(tmp_path, legacy_config, study_db, converted_first):
    from fpdb_3_legacy.Importer import Importer
    from tests.test_ipoker_source_identity_2163 import history as native_history

    converted, native = tmp_path / "converted.txt", tmp_path / "native.xml"
    converted.write_text(history().replace("12345678-9", "123456789"), encoding="utf-8")
    native.write_text(native_history(), encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    paths = (converted, native) if converted_first else (native, converted)
    try:
        for path in paths:
            assert importer.addImportFile(str(path))
            assert importer.runImport()[:3] == (1, 0, 0)
        cursor = study_db.get_cursor()
        try:
            cursor.execute("SELECT siteHandNo FROM Hands ORDER BY siteHandNo")
            converted_id, native_id = [row[0] for row in cursor.fetchall()]
            assert converted_id < 0 and native_id == 123456789
            cursor.execute("SELECT DISTINCT g.siteId FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId")
            assert cursor.fetchall() == [(14,)]
        finally:
            cursor.close()
        repeat = tmp_path / "repeat-converted.txt"
        repeat.write_bytes(converted.read_bytes())
        assert importer.addImportFile(str(repeat))
        assert importer.runImport()[:3] == (0, 1, 0)
    finally:
        importer.database = None
        importer.close()
