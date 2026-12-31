"""Check-raise V2 labels the first response to the opening wager only."""

from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture
from tests.test_raise_eligibility import _parsed_stats


def _check_raise_hand(street: int, branch: str, game: str = "Hold'em No Limit") -> str:
    # A opens, Hero and B call. A has exactly 8 BB behind on the flop.
    # For later streets A has the same amount behind after the prior checks.
    cards = "4c 8h" if game == "Hold'em No Limit" else "4c 8h 5d 6d"
    pot_limit = game == "Omaha Pot Limit"
    short_stack = "1.10" if pot_limit else "1.45"
    b_stack = short_stack if branch == "all-in-call" else "10"
    a_stack = "10" if branch == "intervening-raise" else short_stack
    opening = "A: raises $0.20 to $0.30\nHero: calls $0.25\nB: calls $0.20" if pot_limit else (
        "A: raises $0.55 to $0.65\nHero: calls $0.60\nB: calls $0.55"
    )
    hand = f"""PokerStars Game #99000000160: {game} ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test V2' 3-max Seat #1 is the button
Seat 1: A (${a_stack} in chips)
Seat 2: Hero ($10 in chips)
Seat 3: B (${b_stack} in chips)
Hero: posts small blind $0.05
B: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Hero [{cards}]
{opening}
"""
    headings = ["*** FLOP *** [2s 7d 9c]", "*** TURN *** [2s 7d 9c] [Jh]", "*** RIVER *** [2s 7d 9c Jh] [Qs]"]
    for number, heading in enumerate(headings, start=1):
        hand += heading + "\nHero: checks\nB: checks\n"
        if number == street:
            break
        hand += "A: checks\n"
    hand += "A: bets $0.80" + ("" if branch == "intervening-raise" else " and is all-in") + "\n"
    pot = 0.90 if pot_limit else 1.95
    if branch == "fold":
        hand += "B: folds\nHero: calls $0.80\n"
        pot += 1.60
    elif branch in ("call", "all-in-call"):
        hand += "B: calls $0.80" + (" and is all-in" if branch == "all-in-call" else "") + "\nHero: calls $0.80\n"
        pot += 2.40
    elif branch == "raise":
        hand += "B: calls $0.80\nHero: raises $0.80 to $1.60\nB: folds\n"
        pot += 3.20
    else:
        hand += "B: raises $0.80 to $1.60\nHero: calls $1.60\nA: calls $0.80\n"
        pot += 4.80
    hand += f"Hero collected ${pot:.2f} from pot\n*** SUMMARY ***\nTotal pot ${pot:.2f} | Rake $0\n"
    return hand


@pytest.mark.parametrize("street", [1, 2, 3])
@pytest.mark.parametrize(
    "branch,expected",
    [
        ("fold", (False, False)),
        ("call", (True, False)),
        ("raise", (True, True)),
        ("all-in-call", (False, False)),
        ("intervening-raise", (False, False)),
    ],
)
def test_first_response_and_responder_rights(street, branch, expected):
    _, stats = _parsed_stats(_check_raise_hand(street, branch))
    hero = stats.handsplayers["Hero"]
    assert (hero[f"street{street}CheckRaiseChanceV2"], hero[f"street{street}CheckRaiseDoneV2"]) == expected
    assert hero[f"street{street}CheckCallRaiseChance"] is True


@pytest.mark.parametrize("branch", ["call", "raise"])
def test_uncertified_pot_limit_rights_remain_unknown(branch):
    _, stats = _parsed_stats(_check_raise_hand(1, branch, "Omaha Pot Limit"))
    hero = stats.handsplayers["Hero"]
    assert (hero["street1CheckRaiseChanceV2"], hero["street1CheckRaiseDoneV2"]) == (None, None)


@pytest.mark.parametrize(
    "branch,expected", [("fold", (0, 0)), ("call", (1, 0)), ("raise", (1, 1)), ("intervening-raise", (0, 0))]
)
def test_v2_persists_and_rebuilds(tmp_path, branch, expected):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    database = Database(config)
    database.recreate_tables()
    path = tmp_path / "synthetic.txt"
    path.write_text(_check_raise_hand(1, branch), encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    try:
        add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] == 1
        cursor = database.get_cursor()

        def verify():
            cursor.execute(
                """SELECT hp.street1CheckRaiseChanceV2, hp.street1CheckRaiseDoneV2
                   FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId WHERE p.name = 'Hero'"""
            )
            assert cursor.fetchall() == [expected]
            cursor.execute(
                """SELECT sum(hc.street1CheckRaiseChanceV2), sum(hc.street1CheckRaiseDoneV2)
                   FROM HudCache hc JOIN Players p ON p.id = hc.playerId WHERE p.name = 'Hero'"""
            )
            assert cursor.fetchall() == [expected]

        verify()
        database.rebuild_cache(None, None, "HudCache")
        verify()
    finally:
        importer.close()
        database.disconnect()


def test_checked_through_street_has_no_check_raise_opportunity():
    history = _check_raise_hand(1, "call").split("A: bets $0.80", 1)[0]
    history += "A: checks\nHero collected $1.95 from pot\n*** SUMMARY ***\nTotal pot $1.95 | Rake $0\n"
    _, stats = _parsed_stats(history)
    hero = stats.handsplayers["Hero"]
    assert hero["street1CheckRaiseChanceV2"] is False
    assert hero["street1CheckRaiseDoneV2"] is False
    assert hero["street1CheckCallRaiseChance"] is False
