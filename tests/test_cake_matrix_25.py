"""Cake header recognition does not establish a positive stake."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.CakeToFpdb import Cake
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial


@pytest.mark.parametrize(
    ("blinds", "positive"),
    [
        pytest.param("0/10/20", True, id="CAKE-00"),
        pytest.param("-1/-1/0", False, id="CAKE-01"),
    ],
)
def test_tournament_header_blinds(blinds, positive):
    header = (
        f"Hand#2865A31455000004 - $1,200 Guaranteed T10687573 -- CASH -- "
        f"$9 + $0.9 -- 10 Max -- Table 1 -- {blinds} NL Hold'em -- 2012/02/07 - 23:01:32\n"
        "***SHOW DOWN***\n"
    )
    parser = Cake.__new__(Cake)
    if not positive:
        with pytest.raises(FpdbHandPartial, match="unknown blinds"):
            parser.determineGameType(header)
        return
    info = parser.determineGameType(header)
    assert info["type"] == "tour"
    assert (Decimal(info["sb"]), Decimal(info["bb"])) == (Decimal(10), Decimal(20))
