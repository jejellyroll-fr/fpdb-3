"""Synthetic source, persistence, HUD and Research controls for Check-Raise V2 (#1605)."""

from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.stats_postflop import check_raise_street
from tests.helpers import analytics_golden as golden
from tests.test_wave2_check_raise import _check_raise_hand


@pytest.mark.parametrize("game", ["Hold'em No Limit", "Omaha Pot Limit"])
@pytest.mark.parametrize(
    "branch,nlhe,source",
    [
        ("fold", (0, 0), ("A", 80)),
        ("call", (1, 0), ("A", 80)),
        ("raise", (1, 1), ("A", 80)),
        ("all-in-call", (0, 0), ("A", 80)),
        ("intervening-raise", (0, 0), ("B", 160)),
    ],
)
def test_check_raise_source_cache_hud_and_research(tmp_path, game, branch, nlhe, source):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    database = Database(config)
    database.recreate_tables()
    path = tmp_path / "synthetic.txt"
    path.write_text(_check_raise_hand(1, branch, game), encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    expected = nlhe if game == "Hold'em No Limit" or branch == "intervening-raise" else (None, None)
    try:
        assert importer.addImportFile(str(path), "PokerStars", source_declaration=SourceDeclaration(
            "PokerStars.COM", SourceKind.NATIVE
        ))
        assert importer.runImport()[0] == 1
        cursor = database.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        hand_id = cursor.fetchone()[0]
        cursor.execute("SELECT id FROM Players WHERE name = 'Hero'")
        hero_id = cursor.fetchone()[0]
        # The response is linked to the actual live wager, including an
        # intervening raise. Research retains the factual action independently
        # of whether its legal opportunity can be certified.
        cursor.execute(
            """SELECT si.facingPlayer, si.facingAmount
               FROM HandsSituations si JOIN Players p ON p.id = si.playerId
               WHERE si.handId = ? AND p.name = 'Hero' AND si.street = 1
                 AND si.response IN ('call', 'fold', 'raise') ORDER BY si.actionNo""",
            (hand_id,),
        )
        assert cursor.fetchone() == source

        def verify():
            cursor.execute(
                """SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2
                   FROM HandsPlayers WHERE handId = ? AND playerId = ?""",
                (hand_id, hero_id),
            )
            assert cursor.fetchone() == expected
            cursor.execute(
                """SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2
                   FROM HudCache WHERE playerId = ?""",
                (hero_id,),
            )
            assert cursor.fetchone() == expected
            hud = database.get_stats_from_hand(hand_id)
            assert (hud[hero_id]["ccr_opp_1"], hud[hero_id]["cr_1"]) == expected
            formatted = check_raise_street(hud, hero_id, 1, "Flop check-raise")
            if expected in ((None, None), (0, 0)):
                assert formatted[1] in ("-", "NA")
            else:
                assert formatted[4] == f"({expected[1]}/{expected[0]})"
            query = Query(
                metric="opportunities", filters={"street": "flop", "situation": "check_raise"}, group_by=("player",)
            )
            research = {row.group["player"]: row.opportunities for row in run_query(database, query).rows}
            assert research.get("Hero", 0) == int(branch == "raise")

        verify()
        database.rebuild_cache(None, None, "HudCache")
        verify()
    finally:
        importer.close()
        database.disconnect()
