"""Compare read-only squeeze reconstruction with real parser output."""

from pathlib import Path

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.squeeze_rederivation import (
    SqueezeFlags,
    UnsupportedSqueezeEvidence,
    compare_squeeze_flags,
    rederive_nlhe_squeeze,
)
from tests.test_raise_eligibility import _Config


def _parse(text):
    parser = PokerStars(config=_Config())
    parser.obs = text
    parser.index = 0
    parser.readFile = lambda: True
    for raw in parser.allHandsAsList():
        yield parser.processHand(raw)


def test_real_fixture_matches_imported_squeeze_flags():
    root = Path(__file__).resolve().parents[1]
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    count = chances = done = 0
    for hand in _parse(fixture.read_text()):
        stats = DerivedStats()
        stats.getStats(hand)
        stored = {
            player: SqueezeFlags(bool(row["street0_SqueezeChance"]), bool(row["street0_SqueezeDone"]))
            for player, row in stats.handsplayers.items()
        }
        status, changes = compare_squeeze_flags(hand, stored, source_complete=True)
        assert status == "unchanged", (hand.handid, status, changes)
        count += 1
        chances += sum(flags.chance for flags in stored.values())
        done += sum(flags.done for flags in stored.values())
    assert count == 78
    assert chances > 0 and done > 0


def test_comparison_detects_changed_flags_and_rejects_missing_players():
    from tests.test_wave2_preflop import _history

    hand = next(_parse(_history("10.00", "folds")))
    derived = rederive_nlhe_squeeze(hand)
    assert any(flags.chance for flags in derived.values())
    stored = dict(derived)
    player = next(player for player, flags in derived.items() if flags.chance)
    stored[player] = SqueezeFlags(False, False)
    assert compare_squeeze_flags(hand, stored, source_complete=True) == ("repairable", {player: derived[player]})
    assert compare_squeeze_flags(hand, stored) == ("replay_required", {})
    assert compare_squeeze_flags(hand, {player: SqueezeFlags(False, True)}, source_complete=True) == (
        "reimport_required", {}
    )
    del stored[player]
    assert compare_squeeze_flags(hand, stored, source_complete=True) == ("reimport_required", {})


def test_unsupported_or_unverified_hand_never_produces_a_plan():
    from tests.test_wave2_preflop import _history

    hand = next(_parse(_history("10.00", "folds")))
    hand._source_seats = ()
    with pytest.raises(UnsupportedSqueezeEvidence, match="unverified_source_seats"):
        rederive_nlhe_squeeze(hand)
    assert compare_squeeze_flags(hand, {}, source_complete=True) == ("unsupported", {})
    hand.gametype["limitType"] = "pl"
    with pytest.raises(UnsupportedSqueezeEvidence, match="unsupported_betting_structure"):
        rederive_nlhe_squeeze(hand)


@pytest.mark.parametrize("stack,expected", [("0.20", False), ("0.30", False), ("10.00", True)])
def test_short_stacks_and_responsive_opponents(stack, expected):
    from tests.test_wave2_preflop import _history

    hand = next(_parse(_history(stack, "folds")))
    assert rederive_nlhe_squeeze(hand)["Big"] == SqueezeFlags(expected, False)


def test_missing_verified_seat_map_is_rejected():
    from tests.test_wave2_preflop import _history

    hand = next(_parse(_history("10.00", "folds")))
    hand._verified_source_seats = {}
    with pytest.raises(UnsupportedSqueezeEvidence, match="unverified_source_seats"):
        rederive_nlhe_squeeze(hand)
