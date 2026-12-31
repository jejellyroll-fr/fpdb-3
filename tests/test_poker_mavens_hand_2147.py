"""Translate synthetic Mavens ledgers into the shared hand model."""

import pytest

from fpdb_3_legacy.Hand import HoldemOmahaHand
from fpdb_3_legacy.poker_mavens_hand import _utc_time, populate_mavens_holdem
from fpdb_3_legacy.poker_mavens_text import read_mavens_file
from tests.test_poker_mavens_text_2147 import example


def test_legacy_file_context_reaches_hand_model(legacy_config):
    text = example().replace("Version: PM8.00\n", "").replace("Type: Tournament (#42)\n", "")
    record = read_mavens_file("Starting tournament 42\n" + text)[0]
    hand = _hand(legacy_config, record.text)
    with pytest.raises(ValueError, match="run identity"):
        populate_mavens_holdem(hand, record.text, server_timezone="UTC")
    assert not hand.players
    header, _ = populate_mavens_holdem(hand, record.text, server_timezone="UTC", tournament=record.tournament)
    assert hand.tourNo == header.tournament == "42"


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
    assert "Cedar" not in hand.holecards["PREFLOP"]
    assert "Cedar" not in hand.shown


def _hand(legacy_config, text):
    return HoldemOmahaHand(
        legacy_config, None, "PokerStars.COM",
        {"type": "tour", "base": "hold", "category": "holdem", "limitType": "nl", "sb": "500", "bb": "1000"},
        text, builtFrom="HTTP_CAPTURE",
    )


def test_fold_and_show_and_partial_cards(legacy_config):
    text = example().replace("Cedar folds", "Cedar folds and shows [Ah]")
    hand = _hand(legacy_config, text)
    populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert "Cedar" in hand.folded and "Cedar" in hand.shown
    assert hand.holecards["PREFLOP"]["Cedar"][1] == ["Ah", "0x"]
    assert any(action[0:2] == ("Cedar", "folds") for action in hand.actions["PREFLOP"])


@pytest.mark.parametrize("board", [
    "** Flop ** [2c]", "** Turn ** [Ts]", "** Flop ** [2c 4d 7h]\n** Flop ** [2c 4d 7h]",
    "** Flop ** [2c 4d 7h]\n** Turn ** [2c]",
])
def test_invalid_boards_do_not_mutate_hand(legacy_config, board):
    text = example().replace("** Hole Cards **", board + "\n** Hole Cards **")
    hand = _hand(legacy_config, text)
    with pytest.raises(ValueError, match="board"):
        populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert not hand.players


def test_combined_blind_preserves_dead_and_live_chips(legacy_config):
    text = example(True).replace("Aster (9075)", "Aster (9575)").replace(
        "Aster posts small blind 500\nBeryl posts big blind 1000", "Aster posts small & big blind 1500"
    ).replace("calls 3000", "calls 4000").replace("refunded 5000", "refunded 5500")
    hand = _hand(legacy_config, text)
    _, ledger = populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert hand.pot.common["Aster"] == 575
    assert hand.pot.committed["Aster"] + hand.pot.common["Aster"] == ledger.committed["Aster"]
