"""Fixed-limit draw histories can use unlisted betting levels."""

import re
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.parser_debug import _build_converter, detect
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def test_full_tilt_draw_with_unlisted_limits_round_trips() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/FTP/Draw/3-Draw-Limit-USD-1500-3000-201101.FTP.Archive.sample.txt"
    )
    config = Config()
    _, file, _ = detect(str(source), config)
    parser = _build_converter(file, config)
    parser.start()
    hand = parser.getProcessedHands()[0]
    output = StringIO()
    hand.writeHand(output)
    text = output.getvalue()
    assert "($1500.00/$3000.00)" in text.splitlines()[0]
    restored = PokerStars(config=config, autostart=False).processHand(text)
    assert restored.actions == hand.actions
    assert restored.totalpot == hand.totalpot
    assert Decimal(restored.gametype["bb"]) == Decimal("1500")
    corrupted, count = re.subn(r"(posts big blind \$)1500(?:\.00)?", r"\g<1>1400", text)
    assert count == 1
    with pytest.raises(FpdbParseError):
        PokerStars(config=config, autostart=False).processHand(corrupted)
    contradictory = text.replace("($1500.00/$3000.00)", "($1400.00/$3000.00)")
    with pytest.raises(FpdbParseError):
        PokerStars(config=config, autostart=False).processHand(contradictory)
