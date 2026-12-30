"""Keep native Stud split evidence distinct from the stored settlement."""

from pathlib import Path

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.native_winamax_awards import capture_winamax_stud_awards, compare_winamax_stud_awards
from tests.helpers.analytics_golden import build_config

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt"
)


def test_native_split_disagreement_survives_reload_and_cache_rebuild(tmp_path):
    evidence = capture_winamax_stud_awards(SOURCE.read_text(encoding="utf-8"))
    assert evidence.status == "captured"
    assert [(line.seat, line.amount, line.side) for line in evidence.lines] == [(2, 11400, "HI"), (2, 11400, "LO")]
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
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        names = dict(
            db.connection.execute(
                "SELECT hp.seatNo, p.name FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
                (hand_id,),
            ).fetchall()
        )
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            restored = hand_factory(hand_id, config, db)
            assert restored is not None
            restored.assembleHand()
            comparison = compare_winamax_stud_awards(restored, evidence)
            # The stored award has 178 EUR and one line. The native source
            # records two 114 EUR lines. The 50 EUR difference is treated
            # as uncalled excess by the current parser.
            assert (comparison.status, comparison.reason) == ("conflicting", "native_award_mismatch")
            assert comparison.differences == ((2, 22800, 17800, 2, 1),)
            rows = db.connection.execute(
                "SELECT seatNo, committed, winnings, rake, totalProfit FROM HandsPlayers WHERE handId=? ORDER BY seatNo",
                (hand_id,),
            ).fetchall()
            assert rows == [(1, 8500, 0, 0, -9000), (2, 8500, 17800, 200, 8800)]
            report = run_query(db, Query(metric="total_profit", group_by=("player",)))
            assert {row.group["player"]: row.value for row in report.rows} == {names[1]: -9000, names[2]: 8800}
            cached = dict(
                db.connection.execute(
                    "SELECT p.name, SUM(hc.totalProfit) FROM HudCache hc JOIN Players p ON p.id=hc.playerId "
                    "GROUP BY p.name"
                ).fetchall()
            )
            assert cached == {names[1]: -9000, names[2]: 8800}
    finally:
        db.close_connection()
