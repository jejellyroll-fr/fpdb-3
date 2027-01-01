"""Read cumulative street cards in PokerTracker's iPoker archives."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.PokerTrackerToFpdb import PokerTracker


def test_ipoker_archive_preserves_turn_river_and_river_actions() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/PokerTracker/Flop/PLO-2max-USD-50.00-100.00-201308.iPoker.archive.txt"
    )
    hands = PokerTracker(config=Config(), in_path=str(source), autostart=True).getProcessedHands()
    hand = hands[1]
    assert hand.board["FLOP"] == ["3d", "Ks", "3c"]
    assert hand.board["TURN"] == ["Qd"]
    assert hand.board["RIVER"] == ["Tc"]
    assert any(action[1] == "bets" for action in hand.actions["RIVER"])


def test_cumulative_board_with_conflicting_prefix_is_rejected() -> None:
    parser = PokerTracker(config=Config(), autostart=False)
    hand = SimpleNamespace(streets={"TURN": "[D3 SK C3 DQ]"}, board={"FLOP": ["4d", "Ks", "3c"]}, card=str)
    with pytest.raises(FpdbParseError, match="Board prefix"):
        parser.readCommunityCards(hand, "TURN")
