"""Native fold evidence survives import without inventing split allocations."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.winamax_stud_evidence_store import (
    compare_stored_winamax_stud,
    load_winamax_stud_evidence,
    schema_statement,
    store_winamax_stud_evidence,
)
from tests.helpers.analytics_golden import build_config

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt"
)


def test_native_evidence_survives_duplicate_reopen_and_rebuild(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(SOURCE), "Winamax")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        for rebuild in (False, True):
            if rebuild:
                db.rebuild_cache(None, None, "HudCache")
            [(digest, payload)] = db.connection.execute(
                "SELECT sourceDigest, payload FROM WinamaxStudEvidence"
            ).fetchall()
            assert len(digest) == 64
            data = json.loads(payload)
            assert data["lines"] == [
                {"seat": 2, "amount": 11400, "side": "HI"},
                {"seat": 2, "amount": 11400, "side": "LO"},
            ]
            assert (data["gross"], data["returned"], data["contested"], data["rake"], data["net"]) == (
                23000, 5000, 18000, 200, 17800,
            )
            assert data["components"] is None
            assert "Player0" not in payload
            [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
            stored = load_winamax_stud_evidence(db, hand_id)
            assert stored is not None
            assert stored.source_digest == digest
            assert stored.proof.returned == 5000
            hand = hand_factory(hand_id, config, db)
            assert hand is not None
            hand.assembleHand()
            assert sum(hand.pot.returned.values()) == 50
            assert sorted(seat for seat, *_ in hand.players) == [1, 2]
            assert compare_stored_winamax_stud(hand, stored) == "reconciled_unknown_components"
            assert compare_stored_winamax_stud(hand, None) == "insufficient"
            original = hand.pot.returned.copy()
            name = next(iter(original))
            hand.pot.returned[name] += 1
            assert compare_stored_winamax_stud(hand, stored) == "conflicting"
            hand.pot.returned = original
            committed = hand.pot.committed.copy()
            first, second = sorted(committed)
            hand.pot.committed[first] += Decimal("0.01")
            hand.pot.committed[second] -= Decimal("0.01")
            assert compare_stored_winamax_stud(hand, stored) == "conflicting"
            hand.pot.committed = committed
            store_winamax_stud_evidence(db, hand_id, SOURCE.read_text(encoding="utf-8"))
            assert load_winamax_stud_evidence(db, hand_id) == stored
            with pytest.raises(ValueError, match="conflicting Winamax evidence"):
                store_winamax_stud_evidence(db, hand_id, SOURCE.read_text(encoding="utf-8").replace("Rake 2€", "Rake 3€"))
    finally:
        db.close_connection()


def test_legacy_database_is_not_automatically_migrated(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    try:
        db.connection.execute("DROP TABLE WinamaxStudEvidence")
        db.commit()
        assert load_winamax_stud_evidence(db, 1) is None
        # Explicit provisioning is additive and idempotent.
        db.connection.execute(schema_statement("sqlite"))
        db.connection.execute(schema_statement("sqlite"))
        assert load_winamax_stud_evidence(db, 1) is None
    finally:
        db.close_connection()
