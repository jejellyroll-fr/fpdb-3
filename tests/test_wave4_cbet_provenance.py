"""Independent synthetic controls for C-bet wager attribution (#1454)."""

from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.player_situations import enumerate_situations
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture
from tests.test_raise_eligibility import _parsed_stats
from tests.test_wave2_cbet import _multiway_hand


@pytest.mark.parametrize("game", ["Hold'em No Limit", "Omaha Pot Limit"])
@pytest.mark.parametrize("response", ["raise", "call"])
def test_wager_identity_and_actor_follow_the_last_aggression(game, response):
    history = _multiway_hand(response).replace("Hold'em No Limit", game)
    if game == "Omaha Pot Limit":
        history = history.replace("Dealt to Big [4c 8h]", "Dealt to Big [4c 8h 5d 6d]")
    hand, stats = _parsed_stats(history)
    rows = sorted(
        (r for r in stats.getHandsActions().values() if r["street"] == 1),
        key=lambda r: r["actionNo"],
    )
    # This independent fixture oracle identifies the source action, its
    # action type ID, player, and price, including the intervening raise.
    wagers = [
        (r["actionNo"], r["actionId"], r["player"], r["raiseTo"] or r["amount"])
        for r in rows
        if r["actionType"] in ("bets", "raises")
    ]
    expected_wagers = [(9, 8, "Btn", 40)]
    if response == "raise":
        expected_wagers.append((10, 7, "Small", 120))
    assert wagers == expected_wagers
    situations = {s.action_no: s for s in enumerate_situations(hand, stats.getHandsPlayers(), stats.getHandsActions())}
    small, big = situations[10], situations[11]
    assert (small.player, small.facing_player, small.facing_amount) == ("Small", "Btn", 40)
    expected_source = expected_wagers[-1]
    assert (big.player, big.facing_player, big.facing_amount) == ("Big", expected_source[2], expected_source[3])
    assert ("facing_cbet" in big.labels) is (response == "call")
    assert bool(stats.handsplayers["Big"].get("foldToStreet1CBChance")) is (response == "call")
    assert stats.handsplayers["Small"]["enum_f_cbet_action"] == ("R" if response == "raise" else "C")


def test_delayed_cbet_and_donk_do_not_share_direct_response():
    prefix = _multiway_hand("call").split("*** FLOP ***")[0]
    delayed = (
        prefix
        + """*** FLOP *** [2s 7d 9c]
Small: checks
Big: checks
Btn: checks
*** TURN *** [2s 7d 9c] [Jh]
Small: checks
Big: checks
Btn: bets $0.40
Small: calls $0.40
Big: folds
*** RIVER *** [2s 7d 9c Jh] [Qs]
Small: checks
Btn: checks
Btn collected $1.70 from pot
*** SUMMARY ***
Total pot $1.70 | Rake $0
"""
    )
    _, stats = _parsed_stats(delayed)
    btn = stats.handsplayers["Btn"]
    assert btn["street1CBChance"] and not btn["street1CBDone"]
    assert btn["street2DelayedCBChance"] and btn["street2DelayedCBDone"]
    assert not stats.handsplayers["Big"].get("foldToStreet2CBDone", False)
    assert stats.handsplayers["Big"]["enum_t_cbet_action"] == "N"
    assert not stats.handsplayers["Big"].get("foldToStreet1CBChance", False)

    donk = (
        prefix
        + """*** FLOP *** [2s 7d 9c]
Small: bets $0.40
Big: calls $0.40
Btn: folds
*** TURN *** [2s 7d 9c] [Jh]
Small: checks
Big: checks
*** RIVER *** [2s 7d 9c Jh] [Qs]
Small: checks
Big: checks
Small collected $1.70 from pot
*** SUMMARY ***
Total pot $1.70 | Rake $0
"""
    )
    _, stats = _parsed_stats(donk)
    assert not stats.handsplayers["Btn"].get("street1CBDone", False)
    assert not stats.handsplayers["Big"].get("foldToStreet1CBChance", False)
    assert not stats.handsplayers["Btn"].get("foldToStreet1CBChance", False)


@pytest.mark.parametrize("response", ["raise", "call"])
def test_research_and_live_hud_agree_on_exact_cbet_response(tmp_path, response):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    database = Database(config)
    database.recreate_tables()
    path = tmp_path / "synthetic.txt"
    path.write_text(_multiway_hand(response), encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    try:
        add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] == 1
        cursor = database.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        hand_id = cursor.fetchone()[0]
        cursor.execute("SELECT id, name FROM Players")
        players = dict(cursor.fetchall())

        def verify():
            query = Query(
                metric="fold_frequency", filters={"street": "flop", "situation": "facing_cbet"}, group_by=("player",)
            )
            research = {
                row.group["player"]: (row.opportunities, row.actions) for row in run_query(database, query).rows
            }
            hud = database.get_stats_from_hand(hand_id)
            for player_id, name in players.items():
                expected = (1, 1) if name == "Big" and response == "call" else ((1, 0) if name == "Small" else (0, 0))
                assert research.get(name, (0, 0)) == expected
                assert (hud[player_id]["f_cb_opp_1"], hud[player_id]["f_cb_1"]) == expected

        verify()
        database.rebuild_cache(None, None, "HudCache")
        verify()
    finally:
        importer.close()
        database.disconnect()
