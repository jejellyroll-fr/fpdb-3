"""Verify Everest preflop actions and money through isolated SQL reloads.

The shared scratch configuration requires FPDB_TEST_DATABASES and refuses
unrequested backends. Each fixture uses its own empty server database.
"""

from copy import copy
from decimal import Decimal
from pathlib import Path

import pytest
from test_financial_native_hud_backends_1447 import _config
from test_wave10_backend_parity import _open_scratch_database

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.native_everest_push import capture_everest_push, compare_everest_push

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Everest/Flop"


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
@pytest.mark.parametrize(
    ("filename", "database_name"),
    [
        ("NLHE-USD-0.50-1.00-201203.txt", "fpdb_financial_everest_nlhe_ci"),
        ("LHE-USD-0.02-0.04-201204.txt", "fpdb_financial_everest_lhe_ci"),
    ],
)
def test_everest_native_reload(tmp_path, backend, filename, database_name):
    config = _config(tmp_path, backend, "WinningPoker")
    params = config.get_db_parameters()
    params.update({"db-databaseName": database_name, "db-name": database_name})
    config.hhcs["Everest"] = copy(config.hhcs["PokerStars"])
    config.hhcs["Everest"].converter = "EverestToFpdb"
    source = (ROOT / filename).read_text(encoding="utf-8")
    evidence = capture_everest_push(source)
    assert evidence.status == "captured"
    database = _open_scratch_database(config)
    try:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        importer.database.disconnect()
        importer.database = database
        importer.setCallHud(False)
        try:
            for expected in ((1, 0), (0, 1)):
                target = tmp_path / f"everest-{expected[0]}.txt"
                target.write_text(source, encoding="utf-8")
                importer.addImportFile(str(target), "Everest")
                assert importer.runImport()[:2] == expected
        finally:
            importer.database = None
            importer.close()
        cursor = database.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        [(hand_id,)] = cursor.fetchall()
        for rebuilt in (False, True):
            if rebuilt:
                database.rebuild_cache(None, None, "HudCache")
            hand = hand_factory(hand_id, config, database)
            hand.assembleHand()
            assert compare_everest_push(hand, evidence).status == "balanced"
            actions = [row for row in hand.actions["PREFLOP"] if row[1] != "folds"]
            if filename.startswith("NLHE"):
                assert actions[0][1:5] == ("raises", Decimal("1.50"), Decimal("2.50"), Decimal("1"))
            else:
                assert [row[1] for row in actions] == ["calls", "raises", "calls"]
                assert actions[1][2:5] == (Decimal("0.02"), Decimal("0.04"), Decimal(0))
    finally:
        database.close_connection()
