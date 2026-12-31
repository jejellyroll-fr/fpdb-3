"""Synthetic decision-level controls for five-bet attribution (#1450)."""

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture


class Config:
    def get_import_parameters(self):
        return {"saveActions": True, "callFpdbHud": False, "cacheSessions": False,
                "publicDB": False, "importFilters": [], "handCount": 0,
                "fastFold": False, "ringFilter": True, "tourneyFilter": True}

    def get_site_id(self, _sitename):
        return 32


def history(actions, summary, total):
    return f"""PokerStars Game #99000000145:  Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($20 in chips)
Seat 2: Btn ($20 in chips)
Seat 3: Small ($20 in chips)
Seat 4: Big ($20 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: raises $0.20 to $0.30
Btn: raises $0.70 to $1
Small: raises $1 to $2
Big: folds
{actions}
*** SUMMARY ***
Total pot ${total} | Rake $0
{summary}
"""


def parse(text):
    parser = PokerStars(config=Config())
    parser.obs = text
    parser.index = 0
    parser.readFile = lambda: True
    hands = parser.allHandsAsList()
    assert len(hands) == 1
    hand = parser.processHand(hands[0])
    stats = DerivedStats()
    stats.getStats(hand)
    return stats.handsplayers


def opener_five_bet(all_in=False):
    suffix = " and is all-in" if all_in else ""
    text = history(
        f"Co: raises $2 to $4{suffix}\nBtn: folds\nSmall: folds\n"
        "Uncalled bet ($2) returned to Co\nCo collected $5.10 from pot",
        "Seat 1: Co collected ($5.10)\nSeat 2: Btn folded before Flop\n"
        "Seat 3: Small folded before Flop\nSeat 4: Big folded before Flop", "5.10")
    if all_in:
        text = text.replace("99000000145", "99000000147").replace("Co ($20 in chips)", "Co ($4 in chips)")
    return text


@pytest.mark.parametrize("all_in", [False, True])
def test_opener_five_bet_does_not_attribute_folds_to_four_bet(all_in):
    players = parse(opener_five_bet(all_in))
    assert players["Co"]["street0_FoldTo3BDone"] is False
    assert players["Co"]["street0Aggr"] is True
    assert players["Btn"]["street0_3BDone"] is True
    assert players["Small"]["street0_C4BDone"] is True
    for actor in ("Btn", "Small"):
        assert players[actor].get("street0_FoldTo4BChance", False) is False
        assert players[actor].get("street0_FoldTo4BDone", False) is False


def test_other_player_five_bet_and_six_bet_do_not_relabel_later_folds():
    text = history(
        "Co: raises $2 to $4\nBtn: raises $2 to $6\nSmall: folds\nCo: folds\n"
        "Uncalled bet ($2) returned to Btn\nBtn collected $10.10 from pot",
        "Seat 1: Co folded before Flop\nSeat 2: Btn collected ($10.10)\n"
        "Seat 3: Small folded before Flop\nSeat 4: Big folded before Flop", "10.10")
    players = parse(text)
    for actor in ("Co", "Small"):
        assert players[actor]["street0_FoldTo4BChance"] is False
        assert players[actor]["street0_FoldTo4BDone"] is False

    text = history(
        "Co: calls $1.70\nBtn: raises $2 to $4\nSmall: folds\nCo: folds\n"
        "Uncalled bet ($2) returned to Btn\nBtn collected $6.10 from pot",
        "Seat 1: Co folded before Flop\nSeat 2: Btn collected ($6.10)\n"
        "Seat 3: Small folded before Flop\nSeat 4: Big folded before Flop", "6.10").replace(
            "99000000145", "99000000148"
        )
    players = parse(text)
    assert players["Btn"]["street0_FoldTo4BChance"] is True
    assert players["Btn"]["street0_FoldTo4BDone"] is False
    assert players["Small"]["street0_FoldTo4BChance"] is False
    assert players["Co"]["street0_FoldTo4BChance"] is False


def test_legitimate_fold_to_four_bet_is_preserved():
    text = history(
        "Co: raises $1 to $2\nBtn: folds\nUncalled bet ($1) returned to Co\nCo collected $2.15 from pot",
        "Seat 1: Co collected ($2.15)\nSeat 2: Btn folded before Flop\n"
        "Seat 3: Small folded before Flop\nSeat 4: Big folded before Flop", "2.15")
    text = text.replace("Small: raises $1 to $2", "Small: folds")
    players = parse(text)
    assert players["Btn"]["street0_FoldTo4BChance"] is True
    assert players["Btn"]["street0_FoldTo4BDone"] is True


def side_pot_history():
    return """PokerStars Game #99000000146: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($20 in chips)
Seat 2: Btn ($20 in chips)
Seat 3: Small ($1 in chips)
Seat 4: Big ($20 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: raises $0.20 to $0.30
Btn: calls $0.30
Small: raises $0.70 to $1 and is all-in
Big: raises $1 to $2
Co: folds
Btn: folds
Uncalled bet ($1) returned to Big
Big collected $2.60 from pot
*** SUMMARY ***
Total pot $2.60 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small showed [2c 3c] and lost
Seat 4: Big collected ($2.60)
"""


def test_short_three_bet_all_in_leaves_legal_side_pot_four_bet():
    players = parse(side_pot_history())
    assert players["Small"]["street0_3BDone"] is True
    assert players["Big"]["street0_C4BChance"] is True
    assert players["Big"]["street0_C4BDone"] is True
    assert players["Big"]["street0_4BDone"] is False
    assert players["Btn"]["street0_FoldTo4BChance"] is True
    assert players["Btn"]["street0_FoldTo4BDone"] is True
    assert players["Co"]["street0_4BDone"] is False
    assert players["Co"]["street0_FoldTo3BDone"] is False


@pytest.mark.parametrize("side_pot", [False, True])
def test_five_bet_import_and_rebuilt_caches(tmp_path, side_pot):
    hand_path = tmp_path / "five_bet.txt"
    hand_path.write_text(side_pot_history() if side_pot else opener_five_bet(), encoding="utf-8")
    expected = {"Btn": (1, 1) if side_pot else (0, 0), "Small": (0, 0)}
    db_dir = tmp_path / "db"
    db_dir.mkdir()
    config = golden.build_config(db_dir)
    settings = config.get_import_parameters()
    settings["cacheSessions"] = True
    config.get_import_parameters = lambda: settings
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    add_declared_fixture(importer, hand_path, "PokerStars", "PokerStars.COM")
    importer.runImport()
    cursor = database.get_cursor()

    def check():
        rows = cursor.execute(
            "SELECT p.name, hp.street0_FoldTo4BChance, hp.street0_FoldTo4BDone "
            "FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId"
        ).fetchall()
        assert {name: (chance, done) for name, chance, done in rows}.items() >= expected.items()
        for table in ("HudCache", "PositionsCache"):
            rows = cursor.execute(
                f"SELECT p.name, SUM(c.street0_FoldTo4BChance), SUM(c.street0_FoldTo4BDone) "
                f"FROM {table} c JOIN Players p ON p.id=c.playerId GROUP BY p.name"
            ).fetchall()
            assert {name: (chance, done) for name, chance, done in rows}.items() >= expected.items()
        positions = cursor.execute(
            "SELECT p.name, c.position, c.street0_FoldTo4BChance, c.street0_FoldTo4BDone "
            "FROM PositionsCache c JOIN Players p ON p.id=c.playerId WHERE p.name='Btn'"
        ).fetchall()
        assert positions == [("Btn", "0", *expected["Btn"])]
        hand_id = cursor.execute("SELECT id FROM Hands").fetchone()[0]
        assert database.get_stats_from_hand(hand_id, "ring", num_seats=6)

    check()
    database.rebuild_cache(None, None, "HudCache")
    database.rebuild_cache(None, None, "PositionsCache")
    check()
    database.disconnect()
