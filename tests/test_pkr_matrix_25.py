"""PKR play-money headers must be recognized independently of the symbol."""

from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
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


def test_chip_token_is_only_valid_for_play_money(tmp_path):
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/PKR/Flop/NLHE-10max-play-5-10-201108.txt"
    )
    original = source.read_text(encoding="utf-8")
    converted = original.replace("PLAY MONEY", "Play money").replace("$", "●")
    path = tmp_path / "chips.txt"
    path.write_text(converted, encoding="utf-8")
    hands = Pkr(config=Config(), in_path=str(path), autostart=True).getProcessedHands()
    assert hands
    assert all(hand.gametype["currency"] == "play" for hand in hands)
    assert any(hand.actions["BLINDSANTES"] for hand in hands)
    assert any(hand.actions.get("PREFLOP") for hand in hands)
    assert any(hand.collectees for hand in hands)
    with pytest.raises(FpdbParseError):
        Pkr.__new__(Pkr).determineGameType(converted.replace("Play money", "Real money"))
