"""Reconcile financial report charges with independent fixture amounts."""

from pathlib import Path

import pytest
from test_ipoker_run_it_twice import RIT_FILE

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

WPN = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winning/Flop/PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)


@pytest.mark.parametrize(
    ("room", "source", "filename", "charge"),
    [
        ("WinningPoker", WPN.read_text(encoding="utf-8"), "HH20161002 G741631166.txt", 276 + 24),
        # The XML does not declare rake. Check storage consistency only.
        ("iPoker", RIT_FILE, "session.xml", None),
    ],
)
def test_report_and_cache_charge_totals(tmp_path, room, source, filename, charge):
    if room == "WinningPoker":
        assert "Rake 2.76. JP fee 0.24" in source
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), room)
        assert importer.runImport()[0] == 1
    finally:
        importer.close()

    db = Database(config)
    try:

        def report_charge():
            return sum(row.value for row in run_query(db, Query(metric="total_rake")).rows)

        def cached_charge():
            return db.connection.execute("SELECT SUM(rake) FROM HudCache").fetchone()[0]

        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            pot_charge = db.connection.execute("SELECT SUM(rake) FROM HandsPots").fetchone()[0]
            if charge is not None:
                assert pot_charge == charge
            assert report_charge() == cached_charge() == pot_charge

        # An unchanged pot total must not hide a changed player report.
        db.connection.execute(
            "UPDATE HandsPlayers SET rake=rake+1 WHERE id=(SELECT MIN(id) FROM HandsPlayers WHERE rake>0)"
        )
        assert db.connection.execute("SELECT SUM(rake) FROM HandsPots").fetchone()[0] == pot_charge
        assert report_charge() == pot_charge + 1
        db.rebuild_cache(None, None, "HudCache")
        assert cached_charge() == pot_charge + 1
    finally:
        db.close_connection()
