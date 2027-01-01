"""Verify Mavens tournament identities and settlements after SQL reload."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.poker_mavens_import import MavensImportResult, import_mavens_file
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_poker_mavens_text_2147 import example


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_MAVENS_ENGINES", "").split(","))])
def mavens_db(request, legacy_config):
    with ExitStack() as stack:
        if request.param != "sqlite":
            from tools.wave9_database_parity import _server

            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-mavens-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def import_file(config, db, path, scope="test-server"):
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        return import_mavens_file(
            importer,
            path,
            server_scope=scope,
            server_timezone="UTC",
            buyin_currency="USD",
            max_seats=6,
            native_declared=True,
        )
    finally:
        importer.database = None
        importer.close()


def test_tournament_ledger_and_scoped_ids_after_reconnect(mavens_db, legacy_config, tmp_path):
    path = tmp_path / "synthetic.txt"
    path.write_text(example(True), encoding="utf-8")
    conflict = tmp_path / "conflict.txt"
    conflict.write_text(example(True).replace("Beryl", "Other"), encoding="utf-8")
    assert import_file(legacy_config, mavens_db, path) == MavensImportResult(1, 0, 0, 0)
    mavens_db.commit()
    before = counts(mavens_db)
    fresh = Database(legacy_config)
    try:
        cursor = fresh.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands")
            (hand_id,) = cursor.fetchone()
            cursor.execute(
                "SELECT p.name, hp.startCash, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId"
            )
            assert {name: (start, profit) for name, start, profit in cursor.fetchall()} == {
                "Aster": (907500, 407500),
                "Beryl": (407500, -407500),
            }
        finally:
            cursor.close()
        hand = hand_factory(hand_id, legacy_config, fresh)
        assert hand.handid == "700-2" and hand.tourNo == "42"
        assert hand.totalpot == 8150 and hand.pot.returned == {"Aster": 5000}
        assert import_file(legacy_config, fresh, path) == MavensImportResult(0, 1, 0, 0)
        assert counts(fresh) == before
        result = import_file(legacy_config, fresh, conflict)
        assert result.stored == 0
        assert counts(fresh) == before
        assert import_file(legacy_config, fresh, path, scope="another-server") == MavensImportResult(1, 0, 0, 0)
        cursor = fresh.get_cursor()
        try:
            for table, field in (("HandExternalIds", "handId"), ("TourneyExternalIds", "tourneyId")):
                # The identifiers are fixed table and column names.
                cursor.execute(f"SELECT COUNT(DISTINCT {field}) FROM {table}")  # noqa: S608
                assert cursor.fetchone() == (2,)
        finally:
            cursor.close()
    finally:
        fresh.disconnect()
