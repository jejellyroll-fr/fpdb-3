"""Independent financial checks for the three refreshed native corpus fingerprints."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.CakeToFpdb import Cake
from fpdb_3_legacy.GGPokerToFpdb import GGPoker

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files"


@pytest.mark.parametrize(("filename", "award"), [
    ("NLHE-USD-2-STT-201205.thousand.delimiter.txt", 1836),
    ("NLHE-USD-5.50-Coinflip-201207.txt", 3000),
])
def test_cake_grouped_award_from_source(legacy_config, filename, award):
    parser = Cake(config=legacy_config, in_path=str(ROOT / "tour/Cake/Flop" / filename), autostart=True)
    (hand,) = parser.getProcessedHands()
    assert sum(hand.collectees.values()) == award
    assert hand.totalpot == award
    assert hand.rake == 0


def test_gg_straddle_corpus_has_no_second_button_blind(legacy_config):
    path = ROOT / "cash/GGPoker/Flop/NL-ShortDeck-5max-USD-0.2-202103.txt"
    parser = GGPoker(config=legacy_config, in_path=str(path), autostart=True)
    hand = parser.getProcessedHands()[1]
    assert [a[1] for a in hand.actions["BLINDSANTES"]] == ["straddle", "ante", "ante", "ante", "ante"]
    (raise_action,) = [a for a in hand.actions["PREFLOP"] if a[1] == "raises"]
    assert tuple(raise_action[2:5]) == (Decimal("0.08"), Decimal("0.16"), Decimal("0.00"))
    assert hand.totalpot == Decimal("0.68")
    assert hand.rake == Decimal("0.05")
    assert sum(hand.collectees.values()) == Decimal("0.63")
