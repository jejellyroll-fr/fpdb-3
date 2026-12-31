"""Unknown V2 rights survive incremental cache updates and a full rebuild."""

from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.stats_postflop import check_raise_street
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture
from tests.test_wave2_check_raise import _check_raise_hand


@pytest.mark.parametrize(
    "branches",
    [("raise", "call"), ("intervening-raise", "raise"), ("raise", "intervening-raise")],
)
def test_unknown_v2_after_incremental_import_and_rebuild(tmp_path, branches):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        for index, branch in enumerate(branches):
            path = tmp_path / f"hand-{index}.txt"
            history = _check_raise_hand(1, branch, "Omaha Pot Limit")
            path.write_text(history.replace("99000000160", str(99000000160 + index)), encoding="utf-8")
            add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
            assert importer.runImport()[0] == 1

        cursor = db.get_cursor()
        cursor.execute("SELECT id FROM Players WHERE name = 'Hero'")
        hero = cursor.fetchone()[0]
        cursor.execute("SELECT id FROM Hands ORDER BY id")
        hands = [row[0] for row in cursor.fetchall()]
        assert len(hands) == 2

        def verify():
            cursor.execute(
                "SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HandsPlayers "
                "WHERE playerId = ? ORDER BY handId",
                (hero,),
            )
            expected = [(0, 0) if branch == "intervening-raise" else (None, None) for branch in branches]
            assert cursor.fetchall() == expected
            cursor.execute(
                "SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HudCache WHERE playerId = ?", (hero,)
            )
            assert cursor.fetchall() == [(None, None)]
            # The HUD uses the aggregate cache, so one unknown contribution
            # makes the displayed aggregate unknown for either hand.
            for hand in hands:
                hud = db.get_stats_from_hand(hand)
                assert (hud[hero]["ccr_opp_1"], hud[hero]["cr_1"]) == (None, None)
                assert check_raise_street(hud, hero, 1, "Flop check-raise")[1] in ("-", "NA")
            # Research reports observed situations, independently of V2 legality.
            query = Query(
                metric="opportunities", filters={"street": "flop", "situation": "check_raise"}, group_by=("player",)
            )
            counts = {row.group["player"]: row.opportunities for row in run_query(db, query).rows}
            assert counts.get("Hero", 0) == 1

        verify()
        db.rebuild_cache(None, None, "HudCache")
        verify()
    finally:
        importer.close()
        db.disconnect()
