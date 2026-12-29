"""Check opener and cold four-bet attribution against parsed hands."""

from pathlib import Path

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.opener_four_bet_rederivation import (
    FourBetFlags,
    UnsupportedFourBetEvidence,
    compare_opener_four_bets,
    rederive_nlhe_four_bets,
)
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_raise_eligibility import _Config


def _parse(text):
    parser = PokerStars(config=_Config())
    parser.obs = text
    parser.index = 0
    parser.readFile = lambda: True
    for raw in parser.allHandsAsList():
        yield parser.processHand(raw)


def _history(cold):
    if cold:
        actions = """Under: raises $0.20 to $0.30
Button: raises $0.60 to $0.90
Small: raises $1.80 to $2.70
Big: folds
Under: folds
Button: folds
Uncalled bet ($1.80) returned to Small
Small collected $2.20 from pot
"""
    else:
        actions = """Under: folds
Button: raises $0.20 to $0.30
Small: raises $0.60 to $0.90
Big: folds
Button: raises $1.80 to $2.70
Small: folds
Uncalled bet ($1.80) returned to Button
Button collected $1.95 from pot
"""
    return """PokerStars Game #990000145701: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Four bet test' 4-max Seat #2 is the button
Seat 1: Under ($10 in chips)
Seat 2: Button ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
""" + actions + """*** SUMMARY ***
Total pot $2.20 | Rake $0
Seat 1: Under folded before Flop
Seat 2: Button folded before Flop
Seat 3: Small collected ($2.20)
Seat 4: Big folded before Flop
"""


def _stored(stats, prefix):
    return {player: FourBetFlags(bool(row[prefix + "Chance"]), bool(row[prefix + "Done"]))
            for player, row in stats.handsplayers.items()}


@pytest.mark.parametrize("cold", [False, True])
def test_opener_and_cold_four_bets_remain_distinct(cold):
    hand = next(_parse(_history(cold)))
    result = rederive_nlhe_four_bets(hand)
    stats = DerivedStats()
    stats.getStats(hand)
    assert result.opener == _stored(stats, "street0_4B")
    assert result.cold == _stored(stats, "street0_C4B")
    if cold:
        assert result.cold["Small"] == FourBetFlags(True, True)
        assert not any(flag.chance for flag in result.opener.values())
    else:
        assert result.opener["Button"] == FourBetFlags(True, True)
        assert not any(flag.done for flag in result.cold.values())


def test_fixture_matches_existing_statistics():
    root = Path(__file__).resolve().parents[1]
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    count = 0
    for hand in _parse(fixture.read_text()):
        stats = DerivedStats()
        stats.getStats(hand)
        result = rederive_nlhe_four_bets(hand)
        assert result.opener == _stored(stats, "street0_4B"), hand.handid
        assert result.cold == _stored(stats, "street0_C4B"), hand.handid
        count += 1
    assert count == 78


def test_comparison_requires_complete_source_and_exact_player_rows():
    hand = next(_parse(_history(False)))
    expected = rederive_nlhe_four_bets(hand).opener
    corrupted = dict(expected)
    corrupted["Button"] = FourBetFlags(False, False)
    assert compare_opener_four_bets(hand, corrupted) == ("replay_required", {})
    assert compare_opener_four_bets(hand, corrupted, source_complete=True) == (
        "repairable", {"Button": FourBetFlags(True, True)}
    )
    del corrupted["Button"]
    assert compare_opener_four_bets(hand, corrupted, source_complete=True) == ("reimport_required", {})
    hand._source_seats = ()
    with pytest.raises(UnsupportedFourBetEvidence, match="unverified_source_seats"):
        rederive_nlhe_four_bets(hand)


@pytest.mark.parametrize("stack,expected", [("0.40", False), ("0.70", True)])
def test_opener_reopening_after_short_and_full_three_bet(stack, expected):
    history = f"""PokerStars Game #990000145702: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Four bet reopening' 4-max Seat #2 is the button
Seat 1: Under ($10 in chips)
Seat 2: Button ($10 in chips)
Seat 3: Small (${stack} in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Button [4c 8h]
Under: folds
Button: raises $0.20 to $0.30
Small: raises ${'0.10' if stack == '0.40' else '0.40'} to ${stack} and is all-in
Big: calls ${'0.30' if stack == '0.40' else '0.60'}
Button: folds
Small collected ${'0.80' if stack == '0.40' else '1.40'} from pot
*** SUMMARY ***
Total pot ${'0.80' if stack == '0.40' else '1.40'} | Rake $0
Seat 1: Under folded before Flop
Seat 2: Button folded before Flop
Seat 3: Small collected (${'0.80' if stack == '0.40' else '1.40'})
Seat 4: Big folded before Flop
"""
    hand = next(_parse(history))
    result = rederive_nlhe_four_bets(hand)
    assert result.opener["Button"] == FourBetFlags(expected, False)
    stats = DerivedStats()
    stats.getStats(hand)
    assert result.opener == _stored(stats, "street0_4B")


def test_missing_verified_seat_map_is_rejected():
    hand = next(_parse(_history(False)))
    hand._verified_source_seats = {}
    with pytest.raises(UnsupportedFourBetEvidence, match="unverified_source_seats"):
        rederive_nlhe_four_bets(hand)
