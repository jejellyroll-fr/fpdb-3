"""Direct C-bet responses must face the original wager on that street."""

from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture
from tests.test_raise_eligibility import _parsed_stats


def _multiway_hand(response: str) -> str:
    # Synthetic paired histories. Only the small blind's response changes.
    if response == "raise":
        action = "Small: raises $0.80 to $1.20\nBig: folds\nBtn: folds"
        summary = "Uncalled bet ($0.80) returned to Small\nSmall collected $1.70 from pot"
        pot = "$1.70"
        ending = "Seat 2: Btn folded on the Flop\nSeat 3: Small collected ($1.70)\nSeat 4: Big folded on the Flop"
    else:
        action = "Small: calls $0.40\nBig: folds"
        summary = "*** TURN *** [2s 7d 9c] [Jh]\nSmall: checks\nBtn: checks\n*** RIVER *** [2s 7d 9c Jh] [Qs]\nSmall: checks\nBtn: checks\nBtn collected $1.80 from pot"
        pot = "$1.80"
        ending = "Seat 2: Btn collected ($1.80)\nSeat 3: Small showed [Ah Ad] and lost\nSeat 4: Big folded on the Flop"
    return f"""PokerStars Game #99000000004: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: calls $0.25
Big: calls $0.20
*** FLOP *** [2s 7d 9c]
Small: checks
Big: checks
Btn: bets $0.40
{action}
{summary}
*** SUMMARY ***
Total pot {pot} | Rake $0
Board [2s 7d 9c]
Seat 1: Co folded before Flop
{ending}
"""


@pytest.mark.parametrize("response,expected_chance,expected_enum", [("raise", False, "N"), ("call", True, "F")])
def test_direct_cbet_response_does_not_cross_a_raise(response, expected_chance, expected_enum):
    _, stats = _parsed_stats(_multiway_hand(response))
    small = stats.handsplayers["Small"]
    big = stats.handsplayers["Big"]
    assert small["foldToStreet1CBChance"]
    assert not small.get("foldToStreet1CBDone", False)
    assert small["enum_f_cbet_action"] == ("R" if response == "raise" else "C")
    assert bool(big.get("foldToStreet1CBChance", False)) is expected_chance
    assert bool(big.get("foldToStreet1CBDone", False)) is expected_chance
    assert big.get("enum_f_cbet_action", "N") == expected_enum


def test_call_then_fold_to_raise_keeps_first_cbet_response():
    prefix = _multiway_hand("raise").split("Small: raises")[0]
    hand = (
        prefix
        + """Small: calls $0.40
Big: raises $0.80 to $1.20
Btn: calls $0.80
Small: folds
*** TURN *** [2s 7d 9c] [Jh]
Big: checks
Btn: checks
*** RIVER *** [2s 7d 9c Jh] [Qs]
Big: checks
Btn: checks
Btn collected $3.70 from pot
*** SUMMARY ***
Total pot $3.70 | Rake $0
Board [2s 7d 9c Jh Qs]
Seat 1: Co folded before Flop
Seat 2: Btn collected ($3.70)
Seat 3: Small folded on the Flop
Seat 4: Big showed [4c 8h] and lost
"""
    )
    _, stats = _parsed_stats(hand)
    assert stats.handsplayers["Small"]["enum_f_cbet_action"] == "C"
    assert stats.handsplayers["Small"]["foldToStreet1CBChance"]
    assert not stats.handsplayers["Small"].get("foldToStreet1CBDone", False)
    assert stats.handsplayers["Big"]["enum_f_cbet_action"] == "R"


@pytest.mark.parametrize("street,enum_key", [(2, "enum_t_cbet_action"), (3, "enum_r_cbet_action")])
def test_intervening_raise_on_later_street(street, enum_key):
    prefix = _multiway_hand("raise").split("*** FLOP ***")[0]
    rounds = ["*** FLOP *** [2s 7d 9c]", "*** TURN *** [2s 7d 9c] [Jh]", "*** RIVER *** [2s 7d 9c Jh] [Qs]"]
    for number, heading in enumerate(rounds, start=1):
        prefix += heading + "\nSmall: checks\nBig: checks\nBtn: bets $0.40\n"
        if number == street:
            break
        prefix += "Small: calls $0.40\nBig: calls $0.40\n"
    hand = (
        prefix
        + f"""Small: raises $0.80 to $1.20
Big: folds
Btn: folds
Uncalled bet ($0.80) returned to Small
Small collected ${1.70 + (street - 1) * 1.20:.2f} from pot
*** SUMMARY ***
Total pot ${1.70 + (street - 1) * 1.20:.2f} | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded on the {"Turn" if street == 2 else "River"}
Seat 3: Small collected
Seat 4: Big folded on the {"Turn" if street == 2 else "River"}
"""
    )
    _, stats = _parsed_stats(hand)
    assert stats.handsplayers["Small"][enum_key] == "R"
    assert stats.handsplayers["Big"].get(enum_key, "N") == "N"
    assert not stats.handsplayers["Big"].get(f"foldToStreet{street}CBChance", False)


@pytest.mark.parametrize("response", ["raise", "call"])
def test_persisted_direct_cbet_response_survives_cache_rebuild(tmp_path, response):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    database = Database(config)
    database.recreate_tables()
    hand_path = tmp_path / "synthetic.txt"
    hand_path.write_text(_multiway_hand(response), encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    try:
        add_declared_fixture(importer, hand_path, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] == 1
        cursor = database.get_cursor()

        def verify():
            cursor.execute(
                """SELECT p.name, hp.foldToStreet1CBChance, hp.foldToStreet1CBDone, hp.enum_f_cbet_action
                   FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId"""
            )
            rows = {name: (bool(chance), bool(done), enum) for name, chance, done, enum in cursor.fetchall()}
            assert rows["Small"] == (True, False, "R" if response == "raise" else "C")
            assert rows["Big"] == ((False, False, "N") if response == "raise" else (True, True, "F"))
            cursor.execute(
                """SELECT p.name, sum(hc.cnt_f_face_cbet), sum(hc.cnt_f_call_cbet), sum(hc.cnt_f_raise_cbet)
                   FROM HudCache hc JOIN Players p ON p.id = hc.playerId GROUP BY p.name"""
            )
            hud = {name: (faced, called, raised) for name, faced, called, raised in cursor.fetchall()}
            assert hud["Small"] == ((1, 0, 1) if response == "raise" else (1, 1, 0))
            assert hud["Big"] == ((0, 0, 0) if response == "raise" else (1, 0, 0))

        verify()
        database.rebuild_cache(None, None, "HudCache")
        verify()
    finally:
        importer.close()
        database.disconnect()
