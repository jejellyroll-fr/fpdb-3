"""Everleaf game labels, including native split awards from March 2010."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.EverleafToFpdb import Everleaf
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError

ROOT = Path(__file__).resolve().parents[1]
PLO8 = ROOT / "regression-test-files/cash/Everleaf/Flop/PLO8-10max-USD-0.05-0.10-201003.HU.on.10max.txt"
FLO8 = ROOT / "regression-test-files/cash/Everleaf/Flop/FLO8-10max-USD-0.50-1.00-201003.HU.on.10max.txt"


@pytest.mark.parametrize(
    ("label", "base", "category"),
    [
        ("Omaha", "hold", "omahahi"),
        ("Omaha Hi/Lo", "hold", "omahahilo"),
        ("7 Card Stud", "stud", "studhi"),
        ("7 Card Stud Hi/Lo", "stud", "studhilo"),
        ("Razz", "stud", "razz"),
    ],
)
def test_explicit_game_labels(label: str, base: str, category: str) -> None:
    # These are constructed headers. Razz and Stud Hi/Lo are recognition
    # tests only, and do not establish native import support.
    parser = Everleaf.__new__(Everleaf)
    result = parser.determineGameType(f"$0.05/$0.10 {label} - 2010/03/02 - 19:35:19")
    assert (result["base"], result["category"], result["limitType"]) == (base, category, "fl")
    # Fixed-limit header amounts are bets; the cash blind lookup applies.
    assert (result["sb"], result["bb"], result["currency"]) == ("0.02", "0.05", "USD")


def test_unknown_game_suffix_is_not_silently_truncated() -> None:
    with pytest.raises(FpdbParseError):
        Everleaf.__new__(Everleaf).determineGameType("Blinds $0.05/$0.10 PL Omaha Unknown - 2010/03/02 - 19:35:19")


def test_native_omaha_split_and_unsplit_hands() -> None:
    hands = Everleaf(Config(), str(PLO8), autostart=True).getProcessedHands()
    assert len(hands) == 23
    assert {hand.gametype["category"] for hand in hands} == {"omahahilo"}
    assert {hand.gametype["limitType"] for hand in hands} == {"pl"}
    split = next(hand for hand in hands if hand.handid == "149107795")
    assert split.collectees == {"Hero": Decimal("5.13")}
    assert "wins  low ($2.56)" in split.handText
    assert "wins  high ($ 2.57 USD)" in split.handText
    no_low = next(hand for hand in hands if hand.handid == "149108121")
    assert no_low.gametype["category"] == "omahahilo"
    assert no_low.board["FLOP"] + no_low.board["TURN"] + no_low.board["RIVER"] == ["7d", "Qc", "6s", "Kh", "Qh"]
    # Only two distinct low ranks are on the board, so no low is possible.
    assert no_low.collectees == {"Villain": Decimal("1.71")}
    assert "wins  low" not in no_low.handText


def test_native_fixed_limit_omaha_awards_to_distinct_players() -> None:
    hands = Everleaf(Config(), str(FLO8), autostart=True).getProcessedHands()
    assert len(hands) == 74
    assert {hand.gametype["category"] for hand in hands} == {"omahahilo"}
    split = next(hand for hand in hands if hand.handid == "148736268")
    assert "Villain wins  high ($ 1.90 USD)" in split.handText
    assert "Hero wins  low ($1.90)" in split.handText
    assert split.collectees == {"Villain": Decimal("1.90"), "Hero": Decimal("1.90")}
