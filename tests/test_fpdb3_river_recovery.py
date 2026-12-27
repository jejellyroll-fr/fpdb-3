import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from test_fpdb3_parser_regressions import STARS, parse


@pytest.mark.parametrize(
    "board",
    [
        "Board [4c 5d 8h Ts Ts]",
        "Board [5d 4c 8h Ts 6s]",
        "Board [4c 5d 8h Td 6s]",
        "Board [4c 5d 8h Ts 2h]",
        "Board [4c 5d 8h Ts 6s]\nBoard [4c 5d 8h Ts 7s]",
    ],
)
def test_conflicting_recovery_is_rejected(board):
    text = STARS.replace("Ts] [6s]", "Ts] []").replace("Board [4c 5d 8h Ts 6s]", board)
    with pytest.raises((FpdbHandPartial, FpdbParseError)):
        parse(PokerStars, text)


def test_unknown_private_cards_are_not_recovered():
    with pytest.raises((FpdbHandPartial, FpdbParseError)):
        parse(PokerStars, STARS.replace("Ts] [6s]", "Ts] [2c 3c 4d 5h 6d 7s]"))


def test_flop_conflict_is_not_recovered():
    text = STARS.replace("Ts] [6s]", "Ts] []").replace("*** FLOP *** [4c 5d 8h]", "*** FLOP *** [5d 4c 8h]")
    with pytest.raises((FpdbHandPartial, FpdbParseError)):
        parse(PokerStars, text)
