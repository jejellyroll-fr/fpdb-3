"""Explicit pre-deal sit-out flags must survive source snapshots."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
from fpdb_3_legacy.WinningToFpdb import Winning
from tests.test_raise_eligibility import _Config

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files"


def test_party_explicit_sitout_before_deal():
    path = ROOT / "cash/PartyPoker/Flop/NLHE-6max-USD-5-10-201408.joins.and.posts.bb.txt"
    parser = PartyPoker(config=_Config())
    # This public fixture has unseated anonymized actors later in the hand.
    # Test the source-seat parser independently of the incomplete action stream.
    hand = SimpleNamespace(
        handText=path.read_text(encoding="utf-8"),
        hero="Hero",
        players=[],
        handid="synthetic",
        gametype={"type": "ring"},
        addPlayer=Mock(),
    )
    parser.readPlayerStacks(hand)
    assert any(
        call.args[1] == "Player0" and call.kwargs.get("sitout") is True for call in hand.addPlayer.call_args_list
    )


def test_winning_explicit_sitout_before_deal(monkeypatch):
    path = ROOT / "cash/Winning/Flop/NLHE-9max-USD-0.02-0.05-202104.walk.txt"
    parser = Winning(config=_Config())
    parser.obs, parser.index = path.read_text(encoding="utf-8"), 0
    monkeypatch.setattr(parser, "readFile", lambda: True)
    hand = parser.processHand(parser.allHandsAsList()[0])
    assert next(seat[3] for seat in hand._source_seats if seat[1] == "Player0") is True


def test_ggpoker_explicit_sitout_before_deal():
    parser = GGPoker(config=_Config())
    hand = SimpleNamespace(
        handText="Seat 1: Alpha ($100 in chips) is sitting out\nSeat 2: Beta ($100 in chips)\n*** SUMMARY ***",
        addPlayer=Mock(),
    )
    parser.readPlayerStacks(hand)
    calls = hand.addPlayer.call_args_list
    assert calls[0].args[1] == "Alpha" and calls[0].kwargs.get("sitout") is True
    assert calls[1].args[1] == "Beta" and calls[1].kwargs.get("sitout") is False
