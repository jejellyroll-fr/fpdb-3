"""Financial cache sums retain exact decimal values across numeric backends."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.database_caches import _sum_known


@pytest.mark.parametrize(
    ("previous", "value", "expected"),
    [
        (Decimal("0.10"), 0.2, Decimal("0.30")),
        (0.2, Decimal("0.10"), Decimal("0.30")),
        (Decimal("0"), 0.0, Decimal("0")),
        (None, Decimal("1.25"), Decimal("1.25")),
        (Decimal("1.25"), None, Decimal("1.25")),
        (None, None, None),
        (2, 3, 5),
    ],
)
def test_cache_sum_preserves_known_numeric_values(previous, value, expected):
    result = _sum_known(previous, value)
    assert result == expected
    if isinstance(expected, Decimal):
        assert isinstance(result, Decimal)
