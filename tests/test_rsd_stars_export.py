"""Preserve Serbian dinar amounts when translating iPoker histories."""

from io import StringIO
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.parser_debug import _build_converter, detect
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def test_ipoker_rsd_round_trips_without_changing_currency() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/iPoker/Flop/NLHE-RSD-1.00-2.00-201210.Serbian.Dinar.txt"
    )
    config = Config()
    _, file, _ = detect(str(source), config)
    parser = _build_converter(file, config)
    parser.start()
    hand = parser.getProcessedHands()[0]
    output = StringIO()
    hand.writeHand(output)
    assert hand.gametype["currency"] == "RSD"
    assert "(РСД1/РСД2)" in output.getvalue().splitlines()[0]
    restored = PokerStars(config=config, autostart=False).processHand(output.getvalue())
    assert restored.gametype["currency"] == "RSD"
    assert restored.actions == hand.actions
    assert restored.totalpot == hand.totalpot
    assert {name: amount for name, amount in restored.collectees.items() if amount} == {
        name: amount for name, amount in hand.collectees.items() if amount
    }
