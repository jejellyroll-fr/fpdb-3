"""Verify Everest preflop actions and money through isolated SQL reloads.

The shared scratch configuration requires FPDB_TEST_DATABASES and refuses
unrequested backends. Each fixture uses its own empty server database.
"""

from copy import copy
from decimal import Decimal
from pathlib import Path

import pytest
from defusedxml import ElementTree as ET
from test_financial_native_hud_backends_1447 import _config
from test_wave10_backend_parity import _open_scratch_database

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.native_everest_push import capture_everest_push, compare_everest_push

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Everest/Flop"

# Native BET amounts are added chips. These sequences and profits are pinned
# from the two public XML histories, including the uncalled PUSH amounts.
EXPECTED = {
    "NLHE": (
        [
            (5, "folds"),
            (9, "raises", "1.50", "2.50", "1"),
            (0, "raises", "5", "7.50", "2.50"),
            (1, "folds"),
            (2, "folds"),
            (3, "folds"),
            (9, "folds"),
        ],
        {0: 400, 1: 0, 2: -50, 3: -100, 5: 0, 9: -250},
    ),
    "LHE": (
        [
            (3, "folds"),
            (4, "folds"),
            (5, "folds"),
            (0, "calls", "0.02"),
            (2, "raises", "0.02", "0.04", "0"),
            (0, "calls", "0.02"),
        ],
        {0: -4, 2: 4, 3: 0, 4: 0, 5: 0},
    ),
}


def check_native_actions_and_cache(database, hand, source, kind):
    native = ET.fromstring("<root>" + source + "</root>").find(".//HAND")
    assert native is not None
    seats = {row.attrib["name"]: int(row.attrib["position"]) for row in native.findall("SEAT")}
    actions, profits = EXPECTED[kind]
    actual = []
    for row in hand.actions["PREFLOP"]:
        seat = seats[row[0]]
        if row[1] == "folds":
            actual.append((seat, row[1]))
        elif row[1] == "calls":
            actual.append((seat, row[1], row[2]))
        else:
            actual.append((seat, row[1], *row[2:5]))
    expected = [(seat, verb, *(Decimal(amount) for amount in amounts)) for seat, verb, *amounts in actions]
    assert actual == expected

    cursor = database.get_cursor()
    try:
        cursor.execute(
            "SELECT p.name, COUNT(*), SUM(hp.totalProfit) FROM HandsPlayers hp "
            "JOIN Players p ON p.id=hp.playerId GROUP BY p.name"
        )
        stored = {seats[name]: (count, profit) for name, count, profit in cursor.fetchall()}
        cursor.execute(
            "SELECT p.name, COUNT(*), SUM(hc.totalProfit) FROM HudCache hc "
            "JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
        )
        cached = {seats[name]: (count, profit) for name, count, profit in cursor.fetchall()}
        assert stored == cached == {seat: (1, profit) for seat, profit in profits.items()}
    finally:
        cursor.close()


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
    finally:
        database.close_connection()

    database = Database(config)
    try:
        cursor = database.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands")
            [(hand_id,)] = cursor.fetchall()
        finally:
            cursor.close()
        for rebuilt in (False, True):
            if rebuilt:
                database.rebuild_cache(None, None, "HudCache")
            hand = hand_factory(hand_id, config, database)
            hand.assembleHand()
            assert compare_everest_push(hand, evidence).status == "balanced"
            check_native_actions_and_cache(database, hand, source, filename.split("-", 1)[0])
    finally:
        database.close_connection()
