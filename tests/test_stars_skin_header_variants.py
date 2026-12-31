"""Synthetic regressions for skin headers with missing level numbers and fees."""

import re
from decimal import Decimal

from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


def test_pppoker_level_without_number_and_single_buyin(legacy_config):
    source = history("PPPoker", 92001).replace(
        "Hold'em No Limit ($0.05/$0.10 USD)",
        "Tournament #123456789, $5 USD Hold'em No Limit - Level  (0.05/0.10 - Ante 0.01)",
    )
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert hand.gametype["type"] == "tour"
    assert hand.buyin == 500
    assert hand.fee == 0
    assert hand.sitename == "PPPoker"


def test_betplay_grouped_blinds_keep_cop(legacy_config):
    source = re.sub(
        r"\$(\d+(?:\.\d+)?)", lambda m: "$" + str(Decimal(m[1]) * 100000), history("BetPlay", 92002)
    )
    source = source.replace("($5000.00/$10000.00 USD)", "($5,000/$10,000)")
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert hand.gametype["currency"] == "COP"
    assert Decimal(hand.gametype["bb"]) == 10000
    assert hand.totalpot == 10000
