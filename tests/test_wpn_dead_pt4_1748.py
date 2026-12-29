"""A PT4-exported WPN dead post stays dead after import and cache rebuild."""

from pathlib import Path

from test_pt4_database import FakeConn, export_database

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

SOURCE = Path(__file__).resolve().parents[1] / "tests/fixtures/hands/winning/plo8_cap_2026.txt"


def test_pt4_dead_post_preserves_money_and_nonvoluntary_stats(tmp_path):
    source = SOURCE.read_text(encoding="utf-8").replace("*** HOLE CARDS ***", "bob posts dead $0.50\n*** HOLE CARDS ***")
    source = source.replace("61.95", "62.45").replace("30.98", "31.23").replace("30.97", "31.22")
    source = source.replace(" and did not bet", "")
    export = export_database(FakeConn(cash=[(1, "Yatahay Network", None, source)]), tmp_path / "export")
    (path,) = Path(export.folder).rglob("*.txt")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()

    def run_import():
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "WinningPoker")
            return importer.runImport()
        finally:
            importer.close()

    assert run_import()[0] == 1
    assert run_import()[:2] == (0, 1)
    db = Database(config)
    try:
        def verify():
            assert db.connection.execute("SELECT finalPot FROM Hands").fetchall() == [(6400,)]
            assert db.connection.execute("SELECT SUM(collected), SUM(rake) FROM HandsPots").fetchone() == (6245, 155)
            assert db.connection.execute(
                "SELECT hp.street0VPI, hp.street0OpenLimp, hp.street0OpenLimpChance, "
                "hp.raisedFirstIn, hp.raiseFirstInChance FROM HandsPlayers hp "
                "JOIN Players p ON p.id=hp.playerId WHERE p.name='bob'"
            ).fetchall() == [(0, 0, 0, 0, 0)]
            profits = run_query(db, Query(metric="total_profit", group_by=("player",)))
            assert {r.group["player"]: r.value for r in profits.rows}["bob"] == -50

        verify()
        db.rebuild_cache(None, None, "HudCache")
        verify()
    finally:
        db.close_connection()
