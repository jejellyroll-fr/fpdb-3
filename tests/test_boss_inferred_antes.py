"""Boss can report an uncalled all-in before its omitted ante is inferred."""

from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.BossToFpdb import Boss
from fpdb_3_legacy.parser_debug import debug_parse_file

FIXTURE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/tour/Boss/Flop/NLHE-CAD-MTT-201101.txt"
)


def test_inferred_ante_is_reserved_from_uncalled_all_in(legacy_config):
    report = debug_parse_file(FIXTURE, legacy_config, trace_lines=False)
    assert report.hands[44].ok
    hand = Boss(legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[44]
    raise_action = next(a for a in hand.actions["PREFLOP"] if a[1] == "raises")
    assert raise_action[3] == Decimal("3260")
    assert raise_action[-1] is True
    assert hand.pot.returned[raise_action[0]] == Decimal("3060")
    assert min(hand.stacks.values()) == 0
    assert sum(hand.pot.committed.values()) + sum(hand.pot.common.values()) == hand.totalpot == 750
