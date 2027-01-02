"""Uncontracted converters must not promote a grammar match to native origin."""

from fpdb_3_legacy.analytics_query import Query, run_hand_ids
from fpdb_3_legacy.hand_provenance import SourceKind, SourceReason, load_hand_provenance
from fpdb_3_legacy.HandHistoryConverter import HandHistoryConverter
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.MergeToFpdb import Merge
from tests.test_merge_provenance_2164 import history
from tests.test_study_provenance_2164 import study_db


def test_base_converter_keeps_uncontracted_hand_provisional(legacy_config):
    parser = Merge(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = HandHistoryConverter.processHand(parser, history("12", "34"))
    decision = hand.source_provenance
    assert (decision.room, decision.kind, decision.reason) == (
        None, SourceKind.UNKNOWN, SourceReason.COMPATIBILITY,
    )
    assert decision.text_format == "Merge"
    assert not decision.resolved


def test_uncontracted_import_is_reviewable_without_statistics(tmp_path, monkeypatch, legacy_config, study_db):
    # Simulate an adapter that implements the grammar but has no source contract.
    monkeypatch.setattr(Merge, "processHand", HandHistoryConverter.processHand)
    path = tmp_path / "synthetic.txt"
    path.write_text(history("12", "34"), encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        assert importer.addImportFile(str(path))
        assert importer.runImport()[:3] == (1, 0, 0)
        assert importer.provenance_counts == {"format_compatibility": 1}
        cursor = study_db.get_cursor()
        try:
            cursor.execute("SELECT id, sourceResolved FROM Hands")
            ((hand_id, resolved),) = cursor.fetchall()
            assert not resolved
            assert load_hand_provenance(study_db, hand_id).reason == SourceReason.COMPATIBILITY
            cursor.execute("SELECT COALESCE(SUM(n), 0) FROM HudCache")
            assert cursor.fetchone() == (0,)
            assert run_hand_ids(study_db, Query(metric="opportunities")) == []
        finally:
            cursor.close()
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
