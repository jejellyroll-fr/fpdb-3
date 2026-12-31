"""Short-deck exports use the PokerStars game name accepted on reimport."""

from io import StringIO
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.iPoker.dispatcher import get_parser_class_for_path


def test_ipoker_short_deck_round_trips_to_stars() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/iPoker/Flop/6+Holdem-EUR-0.25-0.50-201702.txt"
    )
    config = Config()
    parser = get_parser_class_for_path(str(source))(config=config, in_path=str(source), autostart=True)
    hands = parser.getProcessedHands()
    assert hands
    for hand in hands:
        output = StringIO()
        hand.writeHand(output)
        assert "6+ Hold'em" in output.getvalue().splitlines()[0]
        restored = PokerStars(config=config, autostart=False).processHand(output.getvalue())
        assert restored.gametype["category"] == "6_holdem"
        assert restored.board == hand.board
        assert restored.actions == hand.actions
