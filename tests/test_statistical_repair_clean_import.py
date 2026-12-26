"""Exercise the coordinator against real imported rows and a clean-import oracle.

The oracle is captured before deliberate corruption. It is test-only and does
not certify a production family rederiver.
"""
from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.statistical_repair import SQLiteMaintenanceLock, preview, repair
from tests.helpers.analytics_golden import build_config


def test_squeeze_repair_matches_clean_import_rows_and_caches(tmp_path):
    root = Path(__file__).resolve().parents[1]
    config = build_config(tmp_path, config_file=root / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    try:
        importer.addImportFile(str(fixture), "PokerStars")
        assert importer.runImport()[0] == 78
        cursor = db.get_cursor()

        def players(view):
            return tuple(view.get_cursor().execute(
                "SELECT handId, playerId, street0_SqueezeChance, street0_SqueezeDone, street0VPIChance "
                "FROM HandsPlayers ORDER BY handId, playerId"
            ).fetchall())

        def caches(view):
            return tuple(view.get_cursor().execute(
                "SELECT playerId, SUM(street0_SqueezeChance), SUM(street0_SqueezeDone) "
                f"FROM {table} GROUP BY playerId ORDER BY playerId"  # fixed table names below
            ).fetchall() for table in ("HudCache", "CardsCache", "PositionsCache"))

        clean_players = players(db)
        clean_caches = caches(db)
        hand, player, chance, done, _ = next(row for row in clean_players if row[2:] == (1, 0, 1))
        cursor.execute(
            "UPDATE HandsPlayers SET street0_SqueezeChance = 0 WHERE handId = ? AND playerId = ?", (hand, player)
        )
        db.commit()
        assert players(db) != clean_players

        def assess(view, hand_id, _rule):
            rows = view.get_cursor().execute(
                "SELECT handId, playerId, street0_SqueezeChance, street0_SqueezeDone, street0VPIChance "
                "FROM HandsPlayers WHERE handId = ? ORDER BY playerId", (hand_id,)
            ).fetchall()
            return "unchanged" if tuple(rows) == tuple(r for r in clean_players if r[0] == hand_id) else "repairable"

        def apply(view, hand_id, _rule):
            for h, p, c, d, _ in clean_players:
                if h == hand_id:
                    view.get_cursor().execute(
                        "UPDATE HandsPlayers SET street0_SqueezeChance = ?, street0_SqueezeDone = ? "
                        "WHERE handId = ? AND playerId = ?", (c, d, h, p)
                    )

        def rebuild(view):
            view.rebuild_hand_caches(commit=False)

        options = dict(
            assess=assess, apply=apply, rebuild_caches=rebuild,
            verify=lambda view, h, rule: assess(view, h, rule) == "unchanged",
            verify_caches=lambda view: caches(view) == clean_caches,
            maintenance_lock=SQLiteMaintenanceLock(db), backup_reference="in-memory-test-oracle",
            verify_backup=lambda ref: ref == "in-memory-test-oracle", confirmed=True,
        )
        plan = preview(db, ["squeeze"], assess=assess)
        assert repair(db, plan, **options) == (("squeeze", hand),)
        assert players(db) == clean_players
        assert caches(db) == clean_caches
        assert repair(db, preview(db, ["squeeze"], assess=assess), **options) == ()
    finally:
        importer.close()
        db.disconnect()
