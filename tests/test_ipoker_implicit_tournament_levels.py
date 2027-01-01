"""Tournament XML without per-hand blind tags can still show raised blinds."""

from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.iPokerToFpdb import iPoker
from fpdb_3_legacy.parser_debug import debug_parse_file

FIXTURE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/tour/iPoker/Flop/NLHE-2max-USD-SNG-2000-201210.txt"
)


def test_raised_blinds_are_not_treated_as_combined_posts(legacy_config):
    report = debug_parse_file(FIXTURE, legacy_config, trace_lines=False)
    assert report.hands and all(hand.ok for hand in report.hands)
    hands = iPoker(legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()
    raised = [
        hand for hand in hands
        if any(action[1:3] == ("small blind", Decimal(20)) for action in hand.actions["BLINDSANTES"])
    ]
    assert raised
    for hand in raised:
        assert any(action[1:3] == ("big blind", Decimal(40)) for action in hand.actions["BLINDSANTES"])
        assert sum(hand.pot.common.values()) == 0
        assert sum(hand.pot.committed.values()) == hand.totalpot
