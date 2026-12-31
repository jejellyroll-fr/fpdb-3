"""Preserve the early community card when importing and exporting Courchevel."""

from io import StringIO
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def test_full_tilt_courchevel_board_survives_pokerstars_export(tmp_path) -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/FTP/Flop/PL-Courchevel-6max-play-25-50-201305.txt"
    )
    hand = Fulltilt(config=Config(), in_path=str(source), autostart=True).getProcessedHands()[0]
    assert hand.board["FLOP"] == ["9h", "9s", "Kd"]
    output = StringIO()
    hand.writeHand(output)
    text = output.getvalue()
    assert text.index("*** PRE-FLOP *** [9h]") < text.index("Hero: calls 50")
    assert "*** FLOP *** [9h 9s Kd]" in text
    exported = tmp_path / "stars.txt"
    exported.write_text(text, encoding="utf-8")
    restored = PokerStars(config=Config(), in_path=str(exported), autostart=True).getProcessedHands()[0]
    assert restored.board == hand.board
    assert restored.actions == hand.actions
