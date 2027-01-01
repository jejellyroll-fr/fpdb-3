"""BetOnline histories can omit the tournament buy-in and fee."""

from pathlib import Path

import pytest

from fpdb_3_legacy.BetOnlineToFpdb import BetOnline
from fpdb_3_legacy.parser_debug import debug_parse_file

FIXTURE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/tour/BetOnline/Flop/NLHE-10max-USD-MTT-2011-08.nobuyinfee.txt"
)


@pytest.mark.parametrize(("prefix", "buyin"), [
    ("", ""),
    ("Freeroll ", "Freeroll"),
    ("$10+$1 ", "$10+$1"),
])
def test_tournament_header_without_required_buyin(prefix, buyin):
    header = f"BetOnline Poker Game #123: Tournament #456: {prefix}Hold'em $10/$20 - 2026/01/01 12:00"
    match = BetOnline.re_game_info.search(header)
    assert match is not None
    assert (match["BUYIN"] or "").strip() == buyin
    assert match["TOURNO"] == "456"


def test_notice_and_missing_buyin_do_not_hide_first_hand(legacy_config):
    report = debug_parse_file(FIXTURE, legacy_config, trace_lines=False)
    assert report.hands
    assert all(hand.ok for hand in report.hands)
    parser = BetOnline(legacy_config, in_path=str(FIXTURE), autostart=True)
    first = parser.getProcessedHands()[0]
    assert (first.buyin, first.fee, first.buyinCurrency) == (None, None, None)
