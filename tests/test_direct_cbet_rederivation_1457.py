"""Compare direct C-bet reconstruction with parser statistics."""

from pathlib import Path

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.direct_cbet_rederivation import (
    DirectCbetFlags,
    UnsupportedCbetEvidence,
    compare_direct_cbets,
    direct_cbet_decisions,
    rederive_nlhe_direct_cbets,
)
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_raise_eligibility import _Config
from tests.test_wave2_cbet import _multiway_hand


def _parse(text):
    parser = PokerStars(config=_Config())
    parser.obs = text
    parser.index = 0
    parser.readFile = lambda: True
    for raw in parser.allHandsAsList():
        yield parser.processHand(raw)


def _stored(stats):
    return {
        (street, player): DirectCbetFlags(
            bool(row.get(f"foldToStreet{street}CBChance", False)),
            bool(row.get(f"foldToStreet{street}CBDone", False)),
            row.get(f"enum_{letter}_cbet_action", "N"),
        )
        for player, row in stats.handsplayers.items()
        for street, letter in enumerate(("f", "t", "r"), 1)
    }


@pytest.mark.parametrize("response", ["raise", "call"])
def test_multiway_direct_response_stops_at_raise(response):
    hand = next(_parse(_multiway_hand(response)))
    result = rederive_nlhe_direct_cbets(hand)
    decisions = direct_cbet_decisions(hand)
    assert all(hand.actions["FLOP"][d.wager_index][0] == "Btn" for d in decisions)
    assert all(hand.actions["FLOP"][d.response_index][0] == d.player for d in decisions)
    assert [d.player for d in decisions] == (["Small"] if response == "raise" else ["Small", "Big"])
    assert result[1, "Small"] == DirectCbetFlags(True, False, "R" if response == "raise" else "C")
    assert result[1, "Big"] == (DirectCbetFlags() if response == "raise" else DirectCbetFlags(True, True, "F"))
    stats = DerivedStats()
    stats.getStats(hand)
    assert result == _stored(stats)


def test_native_fixture_matches_all_three_streets():
    root = Path(__file__).resolve().parents[1]
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    count = responses = 0
    for hand in _parse(fixture.read_text()):
        stats = DerivedStats()
        stats.getStats(hand)
        result = rederive_nlhe_direct_cbets(hand)
        assert result == _stored(stats), hand.handid
        count += 1
        responses += sum(flag.chance for flag in result.values())
    assert count == 78 and responses > 0


def test_comparison_rejects_missing_rows_and_unverified_sources():
    hand = next(_parse(_multiway_hand("raise")))
    expected = rederive_nlhe_direct_cbets(hand)
    corrupted = dict(expected)
    corrupted[1, "Small"] = DirectCbetFlags()
    assert compare_direct_cbets(hand, corrupted) == ("replay_required", {})
    assert compare_direct_cbets(hand, corrupted, source_complete=True) == (
        "repairable", {(1, "Small"): DirectCbetFlags(True, False, "R")}
    )
    del corrupted[1, "Small"]
    assert compare_direct_cbets(hand, corrupted, source_complete=True) == ("reimport_required", {})
    hand._source_seats = ()
    with pytest.raises(UnsupportedCbetEvidence, match="unverified_source_seats"):
        rederive_nlhe_direct_cbets(hand)


@pytest.mark.parametrize("street", [2, 3])
def test_later_street_raise_ends_direct_responses(street):
    prefix = _multiway_hand("raise").split("*** FLOP ***")[0]
    headings = ["*** FLOP *** [2s 7d 9c]", "*** TURN *** [2s 7d 9c] [Jh]",
                "*** RIVER *** [2s 7d 9c Jh] [Qs]"]
    for number, heading in enumerate(headings, 1):
        prefix += heading + "\nSmall: checks\nBig: checks\nBtn: bets $0.40\n"
        if number == street:
            break
        prefix += "Small: calls $0.40\nBig: calls $0.40\n"
    history = prefix + """Small: raises $0.80 to $1.20
Big: folds
Btn: folds
Uncalled bet ($0.80) returned to Small
Small collected $3.70 from pot
*** SUMMARY ***
Total pot $3.70 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded
Seat 3: Small collected ($3.70)
Seat 4: Big folded
"""
    hand = next(_parse(history))
    result = rederive_nlhe_direct_cbets(hand)
    assert result[street, "Small"] == DirectCbetFlags(True, False, "R")
    assert result[street, "Big"] == DirectCbetFlags()
    stats = DerivedStats()
    stats.getStats(hand)
    assert result == _stored(stats)


def test_later_fold_to_raise_does_not_replace_first_response():
    prefix = _multiway_hand("raise").split("Small: raises")[0]
    history = prefix + """Small: calls $0.40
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
Seat 1: Co folded before Flop
Seat 2: Btn collected ($3.70)
Seat 3: Small folded on the Flop
Seat 4: Big showed [4c 8h] and lost
"""
    hand = next(_parse(history))
    result = rederive_nlhe_direct_cbets(hand)
    assert result[1, "Small"] == DirectCbetFlags(True, False, "C")
    assert result[1, "Big"] == DirectCbetFlags(True, False, "R")
    stats = DerivedStats()
    stats.getStats(hand)
    assert result == _stored(stats)


def test_missing_verified_seat_map_is_rejected():
    hand = next(_parse(_multiway_hand("raise")))
    hand._verified_source_seats = {}
    with pytest.raises(UnsupportedCbetEvidence, match="unverified_source_seats"):
        rederive_nlhe_direct_cbets(hand)
