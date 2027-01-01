"""Export Entraction's historical text hands to PokerStars format."""

from io import StringIO
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.EntractionToFpdb import Entraction
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def test_entraction_histories_round_trip_with_antes_and_side_pots() -> None:
    directory = Path(__file__).resolve().parents[1] / "regression-test-files/unsupported-sites/entraction"
    config = Config()
    count = 0
    for source in sorted(directory.glob("Table_*.txt")):
        hands = Entraction(config=config, in_path=str(source), autostart=True).getProcessedHands()
        for hand in hands:
            output = StringIO()
            hand.writeHand(output)
            restored = PokerStars(config=config, autostart=False).processHand(output.getvalue())
            for field in ("board", "actions", "totalpot", "rake", "collectees"):
                assert getattr(restored, field) == getattr(hand, field), (source.name, hand.handid, field)
            count += 1
    assert count == 288
