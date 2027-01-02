"""Equal source numbers remain distinct across formats and SQL restarts."""

import json

from fpdb_3_legacy.analytics_query import Query, run_hand_ids
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, load_hand_provenance
from fpdb_3_legacy.Importer import Importer
from tests.test_fulltilt_provenance_2164 import history as fulltilt_history
from tests.test_party_room_boundaries_2163 import history as party_history
from tests.test_stars_room_boundaries_2163 import history as stars_history
from tests.test_study_provenance_2164 import study_db
from tests.test_unibet_provenance_2164 import history as unibet_history

__all__ = ["study_db"]

def test_native_rooms_survive_reverse_reimport_and_cache_rebuild(tmp_path, legacy_config, study_db):
    samples = (
        ("Full Tilt Poker", fulltilt_history(1001)),
        ("PartyPoker", party_history(1001)),
        ("Unibet", unibet_history(1001)),
        ("PokerStars.COM", stars_history("PokerStars", 1001)),
    )

    def import_batch(db, prefix, ordered):
        importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
        importer.database.disconnect()
        importer.database = db
        try:
            for room, text in ordered:
                path = tmp_path / f"{prefix}-{room}.txt"
                path.write_text(text, encoding="utf-8")
                assert importer.addImportFile(str(path), source_declaration=SourceDeclaration(room, SourceKind.NATIVE))
            return importer.runImport()[:3]
        finally:
            importer.database = None
            importer.close()

    def snapshot(db):
        cursor = db.get_cursor()
        try:
            cursor.execute("SELECT h.id,h.siteHandNo,s.name,h.sourceResolved FROM Hands h "
                           "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId ORDER BY s.name")
            rows = cursor.fetchall()
            assert [(int(number), room, bool(resolved)) for _, number, room, resolved in rows] == [
                (1001, room, True) for room in sorted(room for room, _ in samples)
            ]
            for hand_id, _, room, _ in rows:
                source = load_hand_provenance(db, hand_id)
                assert (source.room, source.source_hand_id, source.resolved) == (room, "1001", True)
            ids = {row[0] for row in rows}
            assert set(run_hand_ids(db, Query(metric="opportunities"))) == ids
            return rows
        finally:
            cursor.close()

    assert import_batch(study_db, "first", samples) == (4, 0, 0)
    study_db.commit()
    original = snapshot(study_db)
    study_db.disconnect()
    reopened = Database(legacy_config)
    try:
        assert import_batch(reopened, "reopened", reversed(samples)) == (0, 4, 0)
        reopened.rebuild_cache(None, None, "HudCache")
        reopened.commit()
        assert snapshot(reopened) == original
    finally:
        reopened.disconnect()


def test_older_stars_provenance_without_raw_id_remains_idempotent(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    try:
        first, second = tmp_path / "first.txt", tmp_path / "second.txt"
        first.write_text(stars_history("PokerStars", 1001), encoding="utf-8")
        second.write_bytes(first.read_bytes())
        assert importer.addImportFile(str(first), source_declaration=declaration)
        assert importer.runImport()[:3] == (1, 0, 0)
        cursor = study_db.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands")
            ((hand_id,),) = cursor.fetchall()
            record = load_hand_provenance(study_db, hand_id).to_record()
            assert record.pop("source_hand_id") == "1001"
            query = ("UPDATE Hands SET sourceProvenance=? WHERE id=?"
                     if study_db.sql.query["placeholder"] == "?"
                     else "UPDATE Hands SET sourceProvenance=%s WHERE id=%s")
            cursor.execute(query, (json.dumps(record), hand_id))
            study_db.commit()
        finally:
            cursor.close()
        assert importer.addImportFile(str(second), source_declaration=declaration)
        assert importer.runImport()[:3] == (0, 1, 0)
        assert load_hand_provenance(study_db, hand_id).source_hand_id is None
    finally:
        importer.database = None
        importer.close()


def test_missing_old_source_id_cannot_match_a_different_token():
    from fpdb_3_legacy.hand_admission import _same_source

    old = ("PokerStars.COM", None, None, SourceKind.NATIVE, "declared", None)
    assert _same_source(old, (*old[:5], "1001"), 1001)
    assert not _same_source(old, (*old[:5], "01001"), 1001)
    assert not _same_source(old, (*old[:5], "1002"), 1001)
    assert not _same_source(old, ("PokerBros", *old[1:5], "1001"), 1001)
