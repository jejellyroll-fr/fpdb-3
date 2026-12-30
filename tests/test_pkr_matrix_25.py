"""PKR play-money headers must be recognized independently of the symbol."""

import pytest

from fpdb_3_legacy.PkrToFpdb import Pkr


@pytest.mark.parametrize(
    ("money", "symbol"),
    [
        pytest.param("PLAY MONEY", "$", id="PKR-00"),
        pytest.param("Play money", "●", id="PKR-01"),
    ],
)
def test_play_money_header(money, symbol):
    header = (
        "Table #39445538 - Crown Crusader\n"
        "Starting Hand #1830698145\n"
        "Start time of hand: 26 Aug 2011 15:20:36\n"
        "Last Hand #1830696613\n"
        "Game Type: HOLD'EM\n"
        "Limit Type: NO LIMIT\n"
        "Table Type: RING\n"
        f"Money Type: {money}\n"
        f"Blinds are now {symbol}5 / {symbol}10\n"
    )
    assert Pkr.__new__(Pkr).determineGameType(header)["currency"] == "play"
