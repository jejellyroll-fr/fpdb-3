"""Fixed-limit cash exports announce betting limits in PokerStars format."""

from decimal import Decimal
from io import StringIO
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.parser_debug import _build_converter, detect


def test_ipoker_fixed_limit_archive_round_trips() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/iPoker/Flop/LHE-5-10-10-20-USD-201103.HEM.archive.txt"
    )
    config = Config()
    _, file, _ = detect(str(source), config)
    parser = _build_converter(file, config)
    parser.start()
    hands = parser.getProcessedHands()
    assert hands
    for hand in hands:
        output = StringIO()
        hand.writeHand(output)
        small_bet = Decimal(str(hand.bb))
        assert f"(${small_bet:.2f}/${small_bet * 2:.2f})" in output.getvalue().splitlines()[0]
        restored = PokerStars(config=config, autostart=False).processHand(output.getvalue())
        assert restored.gametype["limitType"] == "fl"
        assert Decimal(restored.gametype["bb"]) == small_bet
        assert restored.actions == hand.actions
        assert restored.board == hand.board
