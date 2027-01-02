"""Verify source evidence and generic export after a SQL restart."""

import pytest

from fpdb_3_legacy.analytics_query import Query, run_decision_ids, run_hand_ids
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, load_hand_provenance
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.pokerstars_export import export_hand
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history
from tests.test_study_provenance_2164 import study_db

__all__ = ["study_db"]  # Re-export the parametrized pytest fixture.


@pytest.mark.parametrize(
    ("header", "room", "attested"),
    [("PokerStars", "PokerMaster", False), ("PokerBros", "PokerMaster", True), ("PokerStars", "Unknown room", True)],
)
def test_converted_room_requires_supported_nonconflicting_evidence(legacy_config, header, room, attested):
    declaration = SourceDeclaration(
        room, SourceKind.CONVERTED, id_namespace="synthetic" if attested else None, preserves_source_ids=attested
    )
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False, source_declaration=declaration)
    with pytest.raises(FpdbParseError):
        parser.processHand(history(header, 1001))


def test_reloaded_sources_remain_distinct_through_export(tmp_path, legacy_config, study_db):
    declarations = [
        SourceDeclaration(
            "PokerBros",
            SourceKind.CONVERTED,
            producer="Synthetic converter",
            id_namespace="PokerBros original hand IDs",
            preserves_source_ids=True,
        ),
        SourceDeclaration(
            "PokerMaster",
            SourceKind.CONVERTED,
            producer="Synthetic converter",
            id_namespace="PokerMaster original hand IDs",
            preserves_source_ids=True,
        ),
        SourceDeclaration("PokerStars.COM", SourceKind.NATIVE),
        None,
    ]
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        for index, declaration in enumerate(declarations):
            source = tmp_path / f"synthetic-{index}.txt"
            source.write_text(history("PokerStars", 1001 if index < 3 else 1002), encoding="utf-8")
            assert importer.addImportFile(str(source), source_declaration=declaration)
            assert importer.runImport()[:3] == (1, 0, 0)
        study_db.commit()
    finally:
        importer.database = None
        importer.close()
    study_db.disconnect()
    reopened = Database(legacy_config)
    try:
        cursor = reopened.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands ORDER BY id")
            ids = [row[0] for row in cursor.fetchall()]
        finally:
            cursor.close()
        assert len(ids) == 4
        sources = [load_hand_provenance(reopened, hand_id) for hand_id in ids]
        assert [(source.room, source.kind, source.resolved) for source in sources] == [
            ("PokerBros", SourceKind.CONVERTED, True),
            ("PokerMaster", SourceKind.CONVERTED, True),
            ("PokerStars.COM", SourceKind.NATIVE, True),
            (None, SourceKind.UNKNOWN, False),
        ]
        assert sources[0].id_namespace != sources[1].id_namespace
        query = Query("opportunities")
        assert set(run_hand_ids(reopened, query)) == set(ids[:3])
        assert {row[0] for row in run_decision_ids(reopened, query)} == set(ids[:3])
        for hand_id in ids:
            hand = hand_factory(hand_id, legacy_config, reopened)
            text = export_hand(hand, legacy_config)
            parsed = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(text)
            assert not parsed.source_provenance.resolved
        reopened.rebuild_hand_caches()
        assert [load_hand_provenance(reopened, hand_id) for hand_id in ids] == sources
        assert set(run_hand_ids(reopened, query)) == set(ids[:3])
    finally:
        reopened.disconnect()
