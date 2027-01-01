"""A repeated, well-formed WPN total must not be accepted as evidence."""

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from tests.test_truncated_history_1754 import _parse, _source


def test_repeated_valid_total_is_rejected():
    source = _source("winning/modern_cash.txt")
    total = "Total pot $1.19 | Rake $0.04 | JP Fee $0.02"
    assert source.count(total) == 1
    with pytest.raises(FpdbHandPartial, match="awards conflict"):
        _parse(source.replace(total, total + "\n" + total), "WinningPoker", "modern")
