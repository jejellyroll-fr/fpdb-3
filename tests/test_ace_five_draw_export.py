"""Preserve A-5 draw variants when translating to PokerStars format."""

from io import StringIO
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.parser_debug import _build_converter, detect


@pytest.mark.parametrize(("relative", "category"), [
    ("FTP/Draw/A5-3-Draw-Limit-USD-0.05-0.10-201104.Sample.txt", "a5_3draw"),
    ("Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt", "a5_3draw"),
    ("KingsClub/Draw/A5-1-Draw-Limit-USD-50-100-202102.txt", "a5_1draw"),
])
def test_ace_five_draw_round_trips(relative, category) -> None:
    source = Path(__file__).resolve().parents[1] / "regression-test-files/cash" / relative
    config = Config()
    _, file, _ = detect(str(source), config)
    parser = _build_converter(file, config)
    parser.start()
    hands = parser.getProcessedHands()
    assert hands
    for hand in hands:
        output = StringIO()
        hand.writeHand(output)
        restored = PokerStars(config=config, autostart=False).processHand(output.getvalue())
        assert restored.gametype["category"] == category
        assert restored.actions == hand.actions
        assert restored.totalpot == hand.totalpot
