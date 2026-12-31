"""Translate synthetic Mavens ledgers into the shared hand model."""

import pytest

from fpdb_3_legacy.Hand import HoldemOmahaHand
from fpdb_3_legacy.poker_mavens_hand import _utc_time, populate_mavens_holdem
from tests.test_poker_mavens_text_2147 import example


@pytest.mark.parametrize("refund", [False, True])
def test_hand_model_preserves_chip_movements(legacy_config, refund):
    text = example(refund)
    gametype = {"type": "tour", "base": "hold", "category": "holdem", "limitType": "nl",
                "sb": "500" if refund else "150", "bb": "1000" if refund else "300", "currency": "T$"}
    # A configured site is used only to construct the shared model in this test.
    hand = HoldemOmahaHand(legacy_config, None, "PokerStars.COM", gametype, text, builtFrom="HTTP_CAPTURE")
    header, settlement = populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert hand.handid == header.hand_number == "700-2"
    assert hand.tourNo == "42"
    assert hand.startTime.isoformat() == "2026-01-02T12:00:00"
    assert {name: hand.pot.committed[name] + hand.pot.common[name] for name in settlement.committed} == settlement.committed
    assert hand.collectees == {"Aster": settlement.awards["Aster"]}


def test_double_board_is_refused_before_mutating_hand(legacy_config):
    text = example().replace("** Hole Cards **", "** Run It Twice **\n** Hole Cards **")
    hand = HoldemOmahaHand(
        legacy_config, None, "PokerStars.COM",
        {"type": "tour", "base": "hold", "category": "holdem", "limitType": "nl", "sb": "150", "bb": "300"},
        text, builtFrom="HTTP_CAPTURE",
    )
    with pytest.raises(ValueError, match="board structure"):
        populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert not hand.players


@pytest.mark.parametrize("time", ["2026-11-01 01:30:00", "2026-03-08 02:30:00"])
def test_ambiguous_server_time_is_not_guessed(time):
    with pytest.raises(ValueError, match="server time"):
        _utc_time(time, "America/New_York")


def test_board_and_shown_cards_are_preserved(legacy_config):
    text = example().replace("Aster wins Pot", "** Flop ** [2c 4d 7h]\n** Turn ** [Ts]\n** River ** [Jc]\n"
                             "Aster shows [Ah Kh] (Ace high)\nBeryl shows [Qs Qd] (Pair)\nAster wins Pot")
    hand = HoldemOmahaHand(
        legacy_config, None, "PokerStars.COM",
        {"type": "tour", "base": "hold", "category": "holdem", "limitType": "nl", "sb": "150", "bb": "300"},
        text, builtFrom="HTTP_CAPTURE",
    )
    populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert len(hand.board["FLOP"]) == 3
    assert len(hand.board["TURN"]) == len(hand.board["RIVER"]) == 1
    assert hand.shown == {"Aster", "Beryl"}


def test_server_summary_cards_do_not_mark_folded_players_as_shown(legacy_config):
    text = example().replace("Cedar (-25) Folded", "Cedar (-25) [Ah Kh] Folded")
    hand = HoldemOmahaHand(
        legacy_config, None, "PokerStars.COM",
        {"type": "tour", "base": "hold", "category": "holdem", "limitType": "nl", "sb": "150", "bb": "300"},
        text, builtFrom="HTTP_CAPTURE",
    )
    populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert "Cedar" in hand.holecards["PREFLOP"]
    assert "Cedar" not in hand.shown
