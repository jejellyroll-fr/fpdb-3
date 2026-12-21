"""GP open-limp counters on the PokerStars 78-hand regression fixture (#1446)."""

from __future__ import annotations

from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden

REPO = Path(__file__).resolve().parents[1]
STARS_FIXTURE = REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
EXTRA_BIG_BLIND_HANDS = (
    35824123646,
    35824150484,
    35824195938,
    35824693077,
    35824834814,
    35825152132,
)


def test_gp_limp_import_counts_only_first_in_opportunities(tmp_path) -> None:
    config = golden.build_config(tmp_path)
    Database(config).recreate_tables()
    importer = Importer(
        caller=None,
        settings={"testData": False, "threads": 1},
        config=config,
        sql=None,
    )
    importer.database = Database(config)
    importer.addImportFile(str(STARS_FIXTURE), "PokerStars")
    importer.runImport()

    database = Database(config)
    cursor = database.get_cursor()
    assert cursor.execute("SELECT count(*) FROM Hands").fetchone()[0] == 78

    # Keep the six additional-BB hands separate from the 72 standard hands.
    standard = cursor.execute(
        """SELECT sum(hp.cnt_gp_limp), sum(hp.street0OpenLimpChance)
           FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
           WHERE h.siteHandNo NOT IN (?, ?, ?, ?, ?, ?)""",
        EXTRA_BIG_BLIND_HANDS,
    ).fetchone()
    extra_bb = cursor.execute(
        """SELECT sum(hp.cnt_gp_limp), sum(hp.street0OpenLimpChance)
           FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
           WHERE h.siteHandNo IN (?, ?, ?, ?, ?, ?)""",
        EXTRA_BIG_BLIND_HANDS,
    ).fetchone()
    all_hands = cursor.execute("SELECT sum(cnt_gp_limp), sum(street0OpenLimpChance) FROM HandsPlayers").fetchone()
    extra_bb_rfi = cursor.execute(
        """SELECT sum(hp.cnt_gp_open_opp)
           FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
           WHERE h.siteHandNo IN (?, ?, ?, ?, ?, ?)""",
        EXTRA_BIG_BLIND_HANDS,
    ).fetchone()[0]
    # The BB in this hand is facing a live straddle with action still unopened.
    # It has both a raise option and a positive-call limp option. Keep the two
    # denominators distinct and pin the newly counted RFI seat explicitly.
    bb_rfi = cursor.execute(
        """SELECT hp.raiseFirstInChance FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
           WHERE h.siteHandNo = ? AND hp.position = 'B'""",
        (35825152132,),
    ).fetchone()[0]
    assert bb_rfi == 1
    assert standard == (28, 216)
    assert extra_bb == (4, 14)
    assert extra_bb_rfi == 20
    assert all_hands == (32, 230)

    # Keep player-level evidence anonymous; each pair is (limps, opportunities).
    per_player = cursor.execute(
        """SELECT sum(hp.cnt_gp_limp), sum(hp.street0OpenLimpChance)
           FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
           WHERE h.siteHandNo NOT IN (?, ?, ?, ?, ?, ?)
           GROUP BY hp.playerId""",
        EXTRA_BIG_BLIND_HANDS,
    ).fetchall()
    assert sum(row[0] for row in per_player) == 28
    assert sum(row[1] for row in per_player) == 216
    assert all(limps <= opportunities for limps, opportunities in per_player)

    # Identify the same SB independently from its four fixture hand-seat
    # decisions, then verify that player's persisted 4/4 row.
    sb_hand_ids = (35824248670, 35824327130, 35824379534, 35824510640)
    sb_ids = {
        cursor.execute(
            """SELECT hp.playerId FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
               WHERE h.siteHandNo = ? AND hp.position = 'S'""",
            (hand_id,),
        ).fetchone()[0]
        for hand_id in sb_hand_ids
    }
    assert len(sb_ids) == 1
    sb_id = next(iter(sb_ids))
    sb = cursor.execute(
        """SELECT sum(cnt_gp_limp), sum(street0OpenLimpChance)
           FROM HandsPlayers WHERE playerId = ? AND position = 'S'""",
        (sb_id,),
    ).fetchone()
    assert sb == (4, 4)

    # The previously reported SB false positive is absent on this exact hand.
    bad_hand_sb = cursor.execute(
        """SELECT coalesce(hp.cnt_gp_limp, 0), coalesce(hp.cnt_gp_open_opp, 0)
           FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
           WHERE h.siteHandNo = 35824777248 AND hp.position = 'S'""",
    ).fetchone()
    assert bad_hand_sb == (0, 0)

    # No player's limp numerator can exceed their eligible first-in denominator.
    violations = cursor.execute(
        """SELECT count(*) FROM HandsPlayers
           WHERE coalesce(cnt_gp_limp, 0) > coalesce(street0OpenLimpChance, 0)""",
    ).fetchone()[0]
    assert violations == 0
