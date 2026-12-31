"""Regression tests for alternate GG header formatting."""

import re
from pathlib import Path

import pytest

from fpdb_3_legacy.GGPokerToFpdb import GGPoker

FIXTURES = Path(__file__).parent / "fixtures" / "hands" / "ggpoker"


@pytest.mark.parametrize("currency", ["$", "¥"])
def test_currency_after_blinds_is_normalized(currency):
    source = f"Poker Hand #123: Hold'em No Limit (0.05{currency}/0.10{currency}) - date\nBody 0.05{currency}"
    normalized = GGPoker._normalize_header(source)
    assert f"({currency}0.05/{currency}0.10)" in normalized
    assert normalized.split("\n")[1] == source.split("\n")[1]
    assert GGPoker.re_game_info.search(normalized)
    assert GGPoker._normalize_header(normalized) == normalized


def test_tournament_ante_and_table_variants(legacy_config):
    source = (FIXTURES / "mtt_ante_in_header.txt").read_text()
    source = source.replace("Level1(100/200(30))", "Level 1(100/200 ante 30 play)")
    source = re.sub(r"(Table '[^']+')", r"\1(123)", source, count=1)
    source = source.replace("8-max Seat", "8-max (Real Money) Seat", 1)
    parser = GGPoker(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(source)
    assert hand.gametype["type"] == "tour"
    assert (hand.gametype["sb"], hand.gametype["bb"]) == ("100", "200")
    assert hand.totalpot == parser.processHand((FIXTURES / "mtt_ante_in_header.txt").read_text()).totalpot
