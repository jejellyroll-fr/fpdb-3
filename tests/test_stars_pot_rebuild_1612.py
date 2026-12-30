"""Rebuild explicitly stored PokerStars tournament layers without source text."""

import os
import tempfile
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.native_stars_tournament import capture_stars_tournament_chips, compare_stars_stored_pots
from tests.helpers.analytics_golden import build_config
from tools.wave9_database_parity import _server

SOURCE = Path(__file__).resolve().parents[1] / "regression-test-files/tour/Stars/Flop/NLHE-9max-SC-MTT-201512.txt"


def _check(tmp_path, config):
    text = SOURCE.read_text(encoding="utf-8-sig").split("\n\n")[0]
    source = tmp_path / "hand.txt"
    source.write_text(text, encoding="utf-8")
    evidence = capture_stars_tournament_chips(text)
    db = Database(config)
    db.recreate_tables()
    db.disconnect()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(source), "PokerStars")
        assert importer.runImport()[0] == 1
    finally:
        importer.close()
    db = Database(config)
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        ((hand_id,),) = cursor.fetchall()
        hand = hand_factory(hand_id, config, db)
        hand.assembleHand()
        rows = hand.handspots
        assert [(r[1], r[5], r[6], r[7]) for r in rows] == [(0, 1604000, 1604000, 0), (1, 2260000, 2260000, 0)]
        hand.assembleHand()
        assert hand.handspots == rows
        cursor.execute(
            "SELECT hp.potId, h.seatNo, hp.collected FROM HandsPots hp JOIN HandsPlayers h "
            "ON h.handId=hp.handId AND h.playerId=hp.playerId ORDER BY hp.potId"
        )
        assert compare_stars_stored_pots(evidence, [(pot, seat, amount // 100) for pot, seat, amount in cursor.fetchall()]).status == "balanced"
        placeholder = db.sql.query["placeholder"]
        cursor.execute(
            "UPDATE HandsPots SET pot=pot+100, collected=collected+100 WHERE handId=? AND potId=0".replace("?", placeholder),
            (hand_id,),
        )
        db.commit()
        invalid = hand_factory(hand_id, config, db)
        invalid.assembleHand()
        assert invalid.handspots == []
    finally:
        cursor.close()
        db.disconnect()


def test_stored_layers_sqlite(tmp_path):
    _check(tmp_path, build_config(tmp_path, config_file="HUD_config.xml.example"))


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["postgresql", "mariadb", "mysql"])
def test_stored_layers_disposable_server(tmp_path, backend):
    if os.name != "posix" or backend not in os.environ.get("FPDB_STARS_POTS_ENGINES", "").split(","):
        pytest.skip("local disposable engine not requested")
    with (
        tempfile.TemporaryDirectory(prefix="fpdb-starpots-", dir="/tmp") as directory,
        _server(backend, Path(directory), os.environ.get("FPDB_STARS_POTS_MYSQL_BINARY")) as params,
    ):
        config = build_config(tmp_path, config_file="HUD_config.xml.example")
        config.get_db_parameters = lambda: params
        _check(tmp_path, config)
