"""Verify native A-5 decisions and monetary ledgers across disposable backends."""

import csv
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import analyze_draw_advantage_hands
from tests.helpers.analytics_golden import build_config
from tools.wave9_database_parity import _server
from tools.wave10_statistical_diff import (
    METRICS,
    NORMALIZED_IDS,
    SOURCES,
    decision_diff,
    expected,
    rate_matches,
    verify_source,
)

ROOT = Path(__file__).resolve().parents[1]

# KingsClub reports these net results directly. Merge's net results follow
# from its blind/bet events and the explicit 5.94 award.
EXPECTED_PROFITS = {
    "KingsClub": {"Player0": -3300, "Player1": -5500, "Player2": -23100,
                  "Player3": -40700, "Player4": -1100, "Hero": 73200},
    "Merge": {"Hero": 294, "Player2": -25, "Player3": -300, "Player4": 0},
}
EXPECTED_POTS = {"KingsClub": (114400, 113900, 500), "Merge": (625, 594, 31)}


def _hands(db):
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id, siteHandNo FROM Hands ORDER BY siteHandNo")
        return {int(site_id): int(hand_id) for hand_id, site_id in cursor.fetchall()}
    finally:
        cursor.close()


def _normalized(rows):
    return [{key: "" if value is None else str(value) for key, value in row.items()
             if key != "analysis_key"} for row in rows]


def _cardinalities(db):
    cursor = db.get_cursor()
    try:
        counts = []
        for query in ("SELECT COUNT(*) FROM Hands", "SELECT COUNT(*) FROM HandsPlayers",
                      "SELECT COUNT(*) FROM HandsActions"):
            cursor.execute(query)
            counts.append(cursor.fetchone()[0])
        return tuple(counts)
    finally:
        cursor.close()


def _ledger_snapshot(db, hand_id):
    """Compare persisted facts by player name, avoiding backend-local IDs."""
    placeholder = db.sql.query["placeholder"]
    queries = (
        "SELECT p.name, hp.seatNo, hp.common, hp.committed, hp.winnings, hp.rake, hp.totalProfit "
        "FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
        f"WHERE hp.handId={placeholder} ORDER BY hp.seatNo",
        "SELECT ha.street, ha.actionNo, ha.streetActionNo, p.name, ha.actionId, ha.amount, "
        "ha.raiseTo, ha.amountCalled, ha.numDiscarded, ha.cardsDiscarded, ha.allIn "
        "FROM HandsActions ha JOIN Players p ON p.id=ha.playerId "
        f"WHERE ha.handId={placeholder} ORDER BY ha.street, ha.actionNo, ha.streetActionNo",
        "SELECT hp.potId, hp.boardId, hp.hiLo, p.name, hp.pot, hp.collected, hp.rake "
        "FROM HandsPots hp JOIN Players p ON p.id=hp.playerId "
        f"WHERE hp.handId={placeholder} ORDER BY hp.potId, hp.boardId, hp.hiLo, p.name",
    )
    cursor = db.get_cursor()
    try:
        result = []
        for query in queries:
            cursor.execute(query, (hand_id,))
            result.append(tuple(cursor.fetchall()))
        return tuple(result)
    finally:
        cursor.close()


def _check_native_ledger(site, ledger):
    players, _actions, pots = ledger
    assert {row[0]: row[6] for row in players} == EXPECTED_PROFITS[site]
    assert tuple(sum(row[index] for row in pots) for index in (4, 5, 6)) == EXPECTED_POTS[site]


def _snapshot(db, config):
    ids = _hands(db)
    assert set(ids) == set(NORMALIZED_IDS.values())
    result = {}
    with (ROOT / "docs/wave10-a5-decision-diff.csv").open(newline="", encoding="utf-8") as source:
        oracle = list(csv.DictReader(source))
    assert len(oracle) == 140
    for site, _, _ in SOURCES:
        hand = hand_factory(ids[NORMALIZED_IDS[site]], config, db)
        hand.stats.getStats(hand)
        report = analyze_draw_advantage_hands({1: hand})
        rows = decision_diff(site, report, hand)
        assert all(row["analysis_key"] == ids[NORMALIZED_IDS[site]] for row in rows)
        for row in rows:
            row["analysis_key"] = NORMALIZED_IDS[site]
        assert _normalized(rows) == _normalized([row for row in oracle if row["site"] == site])
        assert all(rate_matches(rate, expected(site, rate.draw_number, rate.metric))
                   for rate in report.rates if rate.metric in METRICS)
        ledger = _ledger_snapshot(db, ids[NORMALIZED_IDS[site]])
        _check_native_ledger(site, ledger)
        result[site] = (rows, report.rates, report.draw_matrix, ledger)
    assert sum(len(value[0]) for value in result.values()) == 140
    return result


def _exercise(directory, backend):
    with _server(backend, directory, os.environ.get("FPDB_NATIVE_A5_MYSQL_BINARY")) as params:
        config = build_config(directory, config_file=ROOT / "HUD_config.xml.example")
        config.get_db_parameters = lambda: params
        db = Database(config)
        importer = None
        try:
            db.recreate_tables()
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database.disconnect()
            importer.database = db
            for site, _, source in reversed(SOURCES):
                verify_source(site, ROOT / source)
                importer.addImportFile(str(ROOT / source), site)
                assert importer.runImport()[0] == 1
            initial = _snapshot(db, config)
            original_ids = _hands(db)
            original_counts = _cardinalities(db)
            importer.database = None
            importer.close()
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database.disconnect()
            importer.database = db
            for site, _, source in SOURCES:
                duplicate = directory / ("duplicate-" + Path(source).name)
                shutil.copyfile(ROOT / source, duplicate)
                assert importer.addImportFile(str(duplicate), site)
                assert importer.runImport()[:5] == (0, 1, 0, 0, 0)
            assert _hands(db) == original_ids
            assert _cardinalities(db) == original_counts
            assert _snapshot(db, config) == initial
            db.rebuild_cache(None, None, "HudCache")
            db.commit()
            db.disconnect()
            db = Database(config)
            assert _hands(db) == original_ids
            assert _cardinalities(db) == original_counts
            assert _snapshot(db, config) == initial
            return initial
        finally:
            if importer is not None:
                importer.database = None
                importer.close()
            db.disconnect()


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mariadb", "mysql"])
def test_native_a5_sql_parity(backend):
    if backend != "sqlite":
        requested = set(filter(None, os.environ.get("FPDB_NATIVE_A5_ENGINES", "").split(",")))
        if os.name != "posix" or backend not in requested:
            pytest.skip("Disposable server not requested or POSIX unavailable")
    # Short paths also work for database Unix sockets on macOS.
    with tempfile.TemporaryDirectory(prefix="fpdb-a5-", dir="/tmp" if os.name == "posix" else None) as directory:
        root = Path(directory)
        reference_dir = root / "reference"
        reference_dir.mkdir()
        reference = _exercise(reference_dir, "sqlite")
        if backend != "sqlite":
            target_dir = root / "target"
            target_dir.mkdir()
            assert _exercise(target_dir, backend) == reference
