"""A history's recorded total must survive PokerStars export."""

from io import StringIO
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.parser_debug import _build_converter, detect
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def test_betonline_dead_blind_exports_recorded_pot() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/BetOnline/Flop/NLHE-10max-0.25-0.50-201204.post.dead.txt"
    )
    config = Config()
    _, file, _ = detect(str(source), config)
    parser = _build_converter(file, config)
    parser.start()
    hand = parser.getProcessedHands()[0]
    output = StringIO()
    hand.writeHand(output)
    assert "Total pot $14.83 | Rake $0.00" in output.getvalue()
    restored = PokerStars(config=config, autostart=False).processHand(output.getvalue())
    assert restored.totalpot == hand.totalpot
    assert restored.actions == hand.actions
