import pytest
from test_fpdb3_parser_regressions import WINNING, parse

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.WinningToFpdb import Winning


def test_exact_seated_name_wins_over_posts_interpretation():
    text = WINNING.replace("Blue", "Blue posts").replace("Green", "Blue")
    hand = parse(Winning, text)
    assert len(hand.players) == 5
    assert hand.actions["PREFLOP"][0][0] == "Blue posts"


@pytest.mark.parametrize("name", ["Unknown", "Unknown posts"])
def test_unknown_straddler_does_not_create_a_player(name):
    with pytest.raises((FpdbHandPartial, FpdbParseError)):
        parse(Winning, WINNING.replace("Blue straddle", name + " straddle"))
