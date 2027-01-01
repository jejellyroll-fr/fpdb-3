"""KingsClub draw ledgers survive SQL reload and cache rebuild."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiReplayer import TableState
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.test_kingsclub_ari_2142 import ARI
from tests.test_kingsclub_dramadugi_2141 import HISTORY


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_KINGS_DRAW_ENGINES", "").split(","))])
def kings_db(request, legacy_config):
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-kings-draw-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


@pytest.mark.parametrize(
    ("source", "category", "profits", "draws"),
    [
        (HISTORY, "drawmadugi", {"Alpha": -800, "Beta": -800}, ((1, 2), (), ())),
        (
            ARI,
            "ari",
            {"Alpha": 86163, "Bravo": -28837, "Charlie": -28837, "Delta": -28837},
            ((1, 2, 2, 1), (0, 1, 2, 1), (0, 1, 2, 1)),
        ),
    ],
    ids=["dramadugi", "ari"],
)
def test_draw_ledger_after_restart_and_rebuild(kings_db, legacy_config, tmp_path, source, category, profits, draws):
    path = tmp_path / "synthetic.txt"
    path.write_text(source, encoding="utf-8")
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
        importer.database.disconnect()
        importer.database = kings_db
        try:
            assert importer.addImportFile(str(path), "KingsClub")
            assert importer.runImport()[:2] == expected
        finally:
            importer.database = None
            importer.close()
    cursor = kings_db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
        assert cursor.fetchone() is None
        kings_db.rebuild_hand_caches()
        cursor.execute("SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId")
        assert dict(cursor.fetchall()) == profits
    finally:
        cursor.close()
    reopened = Database(legacy_config)
    try:
        hand = hand_factory(hand_id, legacy_config, reopened)
        assert hand.gametype["category"] == category
        state = TableState(hand)
        for street, expected in zip(("DRAWONE", "DRAWTWO", "DRAWTHREE"), draws, strict=True):
            state.startPhase(street)
            actual = tuple(
                int(action[2]) if action[1] == "discards" else 0
                for action in hand.actions[street]
                if action[1] in ("discards", "stands pat")
            )
            assert actual == expected
        if category == "drawmadugi":
            assert hand.board["FLOP"] == ["Kc", "9d", "6h"]
            assert hand.shown == {"Alpha", "Beta"}
        else:
            assert hand.board["FLOPET"] == ["As"]
    finally:
        reopened.disconnect()
