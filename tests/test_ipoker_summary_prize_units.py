"""Standalone iPoker summaries preserve invalid, zero and explicitly labelled prizes."""

import re
from pathlib import Path

import pytest

from fpdb_3_legacy.iPokerSummary import iPokerSummary
from tests.helpers import analytics_golden as golden


@pytest.mark.parametrize(
    ("win", "expected", "currency"),
    [("invalid", None, None), ("N/A", None, None), ("0", 0, "EUR"), ("$0.80", 80, "USD")],
)
def test_summary_prize_evidence(tmp_path, win, expected, currency):
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/tour/iPoker/Flop/NLHE-EUR-SNG-0.50.iPoker.it.txt"
    )
    text = re.sub(r"<win>[^<]*</win>", f"<win>{win}</win>", source.read_text(encoding="utf8"), count=1)
    summary = iPokerSummary(None, golden.build_config(tmp_path), "iPoker", text)
    assert summary.winnings["Player3"] == [expected]
    assert summary.winningsCurrency["Player3"] == [currency]
