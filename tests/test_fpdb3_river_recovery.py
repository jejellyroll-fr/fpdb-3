import pytest
from test_fpdb3_parser_regressions import STARS, parse

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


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


def test_short_prefix_and_blank_turn_keep_legacy_street_parsing():
    text = STARS.replace("*** TURN *** [4c 5d 8h] [Ts]", "*** TURN *** [4c 5d 8h] []")
    text = text.replace("*** RIVER *** [4c 5d 8h Ts] [6s]", "*** RIVER *** [4c 5d 8h] [6s]")
    reader = PokerStars.__new__(PokerStars)
    hand = type("HandStub", (), {"handText": text})()
    assert reader._normalize_missing_river(hand) == text


def test_public_omaha_empty_turn_fixture_uses_existing_recovery():
    from pathlib import Path

    path = (Path(__file__).resolve().parents[1]
            / "regression-test-files/cash/Stars/Flop/6-Card-PLO-6max-USD-0.10-0.25-202208.empty.turncard.txt")
    hand = parse(PokerStars, path.read_text(encoding="utf-8"))
    assert hand.board["TURN"] == ["Jh"]
    assert len(hand.actions["TURN"]) == 3
