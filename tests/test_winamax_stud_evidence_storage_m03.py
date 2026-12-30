"""Native fold evidence survives import without inventing split allocations."""

import json
import os
import tempfile
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.phh_export import phh_export_capability
from fpdb_3_legacy.winamax_stud_evidence_store import (
    compare_stored_winamax_stud,
    load_winamax_stud_evidence,
    schema_statement,
    store_winamax_stud_evidence,
)
from tests.helpers.analytics_golden import build_config
from tools.wave9_database_parity import _server

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt"
)


def _rows(db, query):
    cursor = db.get_cursor()
    try:
        cursor.execute(query)
        return cursor.fetchall()
    finally:
        cursor.close()


def _check_native_evidence(db, config):
    [(digest, payload)] = _rows(db, "SELECT sourceDigest, payload FROM WinamaxStudEvidence")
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
    [(hand_id,)] = _rows(db, "SELECT id FROM Hands")
    stored = load_winamax_stud_evidence(db, hand_id)
    assert stored is not None
    assert stored.source_digest == digest
    assert stored.proof.returned == 5000
    hand = hand_factory(hand_id, config, db)
    assert hand is not None
    hand.assembleHand()
    assert not phh_export_capability(hand).supported
    _check_economic_ledger(hand, stored)
    assert sorted(row.value for row in run_query(db, Query(metric="total_profit", group_by=("player",))).rows) == [
        -9000, 8800,
    ]
    assert sorted(_rows(db, "SELECT hp.seatNo, hp.committed, hp.winnings, hp.rake, hp.totalProfit "
                        "FROM HandsPlayers hp ORDER BY hp.seatNo")) == [
        (1, 8500, 0, 0, -9000), (2, 8500, 17800, 200, 8800),
    ]
    assert sorted(row[0] for row in _rows(db, "SELECT SUM(totalProfit) FROM HudCache GROUP BY playerId")) == [-9000, 8800]
    store_winamax_stud_evidence(db, hand_id, SOURCE.read_text(encoding="utf-8"))
    assert load_winamax_stud_evidence(db, hand_id) == stored
    with pytest.raises(ValueError, match="conflicting Winamax evidence"):
        store_winamax_stud_evidence(db, hand_id, SOURCE.read_text(encoding="utf-8").replace("Rake 2€", "Rake 3€"))


def _check_economic_ledger(hand, stored):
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


def _exercise_native_evidence(config):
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
            _check_native_evidence(db, config)
    finally:
        db.close_connection()


def test_native_evidence_survives_duplicate_reopen_and_rebuild(tmp_path):
    _exercise_native_evidence(build_config(tmp_path, config_file="HUD_config.xml.example"))


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["postgresql", "mariadb", "mysql"])
def test_native_evidence_disposable_server(tmp_path, backend):
    if backend not in os.environ.get("FPDB_WINAMAX_M03_ENGINES", "").split(","):
        pytest.skip("disposable engine not requested")
    with (
        tempfile.TemporaryDirectory(prefix="fpdb-m03-", dir="/tmp") as directory,
        _server(backend, Path(directory), os.environ.get("FPDB_WINAMAX_M03_MYSQL_BINARY")) as params,
    ):
        config = build_config(tmp_path, config_file="HUD_config.xml.example")
        config.get_db_parameters = lambda: params
        _exercise_native_evidence(config)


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
