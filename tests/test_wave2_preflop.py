"""Synthetic decision controls for issue 1449. Squeeze gating is supplied by the integrated PR 1664."""

from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture
from tests.test_raise_eligibility import _Config


def _history(stack: str, action: str) -> str:
    """A 0.30 open and a 0.25 SB call, with 0.10 already posted by BB."""
    if action == "folds":
        bb_action = "Big: folds"
        end = """*** FLOP *** [2s 7d 9c]
Small: checks
Btn: bets $0.40
Small: folds
Uncalled bet ($0.40) returned to Btn
Btn collected $0.70 from pot
*** SUMMARY ***
Total pot $0.70 | Rake $0
Board [2s 7d 9c]
Seat 1: Btn collected ($0.70)
Seat 2: Small folded on the Flop
Seat 3: Big folded before Flop
"""
    elif action == "calls":
        paid = "0.10" if stack == "0.20" else "0.20"
        pot = "0.80" if stack == "0.20" else "0.90"
        bb_action = f"Big: calls ${paid} and is all-in"
        end = f"""*** FLOP *** [2s 7d 9c]
Small: checks
Btn: checks
*** TURN *** [2s 7d 9c] [Jh]
Small: checks
Btn: checks
*** RIVER *** [2s 7d 9c Jh] [Qs]
Small: checks
Btn: checks
*** SHOW DOWN ***
Small: shows [2c 2d] (three of a kind, Deuces)
Btn: shows [Kh Kd] (a pair of Kings)
Big: shows [4c 8h] (high card Queen)
Small collected ${pot} from pot
*** SUMMARY ***
Total pot ${pot} | Rake $0
Board [2s 7d 9c Jh Qs]
Seat 1: Btn showed [Kh Kd] and lost
Seat 2: Small showed [2c 2d] and won (${pot})
Seat 3: Big showed [4c 8h] and lost
"""
    else:
        bb_action = "Big: raises $0.60 to $0.90"
        end = """Btn: folds
Small: folds
Uncalled bet ($0.60) returned to Big
Big collected $0.90 from pot
*** SUMMARY ***
Total pot $0.90 | Rake $0
Seat 1: Btn folded before Flop
Seat 2: Small folded before Flop
Seat 3: Big collected ($0.90)
"""
    return f"""PokerStars Game #990000144901: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Synthetic Wave 2' 3-max Seat #1 is the button
Seat 1: Btn ($10 in chips)
Seat 2: Small ($10 in chips)
Seat 3: Big (${stack} in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Btn: raises $0.20 to $0.30
Small: calls $0.25
{bb_action}
{end}"""


def _stats(history: str) -> DerivedStats:
    parser = PokerStars(config=_Config())
    parser.obs = history
    parser.index = 0
    parser.readFile = lambda: True
    hands = parser.allHandsAsList()
    assert len(hands) == 1
    hand = parser.processHand(hands[0])
    stats = DerivedStats()
    stats.getStats(hand)
    return stats


@pytest.mark.parametrize("stack", ["0.20", "0.30", "10.00"])
def test_fold_retains_vpip_but_raise_right_requires_chips_above_price(stack):
    player = _stats(_history(stack, "folds")).handsplayers["Big"]
    assert player["street0VPIChance"] is True
    assert player["street0VPI"] is False
    assert player["street0AggrChance"] is (stack == "10.00")
    assert player["street0_3BChance"] is (stack == "10.00")
    assert player["street0_3BDone"] is False
    assert player["street0_SqueezeChance"] is (stack == "10.00")
    assert player["street0_SqueezeDone"] is False


@pytest.mark.parametrize("stack", ["0.20", "0.30"])
def test_all_in_call_is_not_a_three_bet_opportunity(stack):
    player = _stats(_history(stack, "calls")).handsplayers["Big"]
    assert player["street0VPIChance"] is True
    assert player["street0VPI"] is True
    assert player["street0AggrChance"] is False
    assert player["street0_3BChance"] is False
    assert player["street0_3BDone"] is False
    assert player["street0_SqueezeChance"] is False
    assert player["street0_SqueezeDone"] is False


def test_deep_squeeze_is_a_three_bet_and_a_voluntary_raise():
    player = _stats(_history("10.00", "raises")).handsplayers["Big"]
    assert player["street0VPI"] is True
    assert player["street0AggrChance"] is True
    assert player["street0_3BChance"] is True
    assert player["street0_3BDone"] is True
    assert player["street0_SqueezeChance"] is True
    assert player["street0_SqueezeDone"] is True


def test_legal_short_all_in_raise_is_a_squeeze():
    history = _history("10.00", "raises").replace("Big ($10.00 in chips)", "Big ($0.40 in chips)")
    history = history.replace("Big: raises $0.60 to $0.90", "Big: raises $0.10 to $0.40 and is all-in")
    history = history.replace("Uncalled bet ($0.60)", "Uncalled bet ($0.10)")
    player = _stats(history).handsplayers["Big"]
    assert player["street0_3BChance"] is True
    assert player["street0_3BDone"] is True
    assert player["street0_SqueezeChance"] is True
    assert player["street0_SqueezeDone"] is True


def test_later_call_only_does_not_erase_earlier_aggression_opportunity():
    history = """PokerStars Game #990000144902: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Synthetic Wave 2' 3-max Seat #1 is the button
Seat 1: Btn ($0.30 in chips)
Seat 2: Small ($10 in chips)
Seat 3: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [Kh Kd]
Btn: calls $0.10
Small: raises $0.20 to $0.30
Big: folds
Btn: calls $0.20 and is all-in
*** FLOP *** [2s 7d 9c]
*** TURN *** [2s 7d 9c] [Jh]
*** RIVER *** [2s 7d 9c Jh] [Qs]
*** SHOW DOWN ***
Btn: shows [Kh Kd] (a pair of Kings)
Small: shows [2c 2d] (three of a kind, Deuces)
Small collected $0.70 from pot
*** SUMMARY ***
Total pot $0.70 | Rake $0
Board [2s 7d 9c Jh Qs]
Seat 1: Btn showed [Kh Kd] and lost
Seat 2: Small showed [2c 2d] and won ($0.70)
Seat 3: Big folded before Flop
"""
    player = _stats(history).handsplayers["Btn"]
    assert player["street0VPI"] is True
    assert player["street0AggrChance"] is True
    assert player["street0Aggr"] is False


@pytest.mark.parametrize("stack,eligible", [("0.20", 0), ("0.30", 0), ("10.00", 1)])
def test_three_bet_opportunity_persists_in_player_and_position_caches(tmp_path, stack, eligible):
    hand_path = tmp_path / "synthetic.txt"
    hand_path.write_text(_history(stack, "folds"), encoding="utf-8")
    db_dir = tmp_path / "db"
    db_dir.mkdir()
    config = golden.build_config(db_dir, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    import_parameters = config.get_import_parameters()
    import_parameters["cacheSessions"] = True
    config.get_import_parameters = lambda: import_parameters
    database = Database(config)
    try:
        database.recreate_tables()
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = database
        add_declared_fixture(importer, hand_path, "PokerStars", "PokerStars.COM")
        importer.runImport()

        def verify():
            cursor = database.get_cursor()
            queries = (
                ("HandsPlayers", "SELECT hp.street0_3BChance, hp.street0_3BDone, hp.street0_SqueezeChance, hp.street0_SqueezeDone FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId WHERE p.name = ?"),
                ("HudCache", "SELECT hc.street0_3BChance, hc.street0_3BDone, hc.street0_SqueezeChance, hc.street0_SqueezeDone FROM HudCache hc JOIN Players p ON p.id = hc.playerId WHERE p.name = ?"),
                ("PositionsCache", "SELECT pc.street0_3BChance, pc.street0_3BDone, pc.street0_SqueezeChance, pc.street0_SqueezeDone FROM PositionsCache pc JOIN Players p ON p.id = pc.playerId WHERE p.name = ?"),
            )
            for table, query in queries:
                row = cursor.execute(query, ("Big",)).fetchone()
                assert row == (eligible, 0, eligible, 0), table

        verify()
        for table in ("HudCache", "PositionsCache"):
            database.rebuild_cache(None, None, table)
        verify()
    finally:
        database.disconnect()
