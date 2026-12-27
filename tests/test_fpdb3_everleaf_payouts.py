from decimal import Decimal

import pytest
from test_fpdb3_parser_regressions import EVERLEAF, ProbeConfig

from fpdb_3_legacy.EverleafToFpdb import Everleaf
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError


def read(text):
    reader = Everleaf(ProbeConfig(), in_path="example.txt", autostart=False, sitename="Everleaf")
    reader.setFileType("", "utf8")
    reader.whole_file = text
    return reader.processHand(text)


def test_horizontal_spacing_and_side_pots():
    text = EVERLEAF.replace(" high ", "\t high   ").replace("from main pot", "from side pot")
    hand = read(text)
    assert dict(hand.collectees) == {"Hero": Decimal("23.70"), "Coral": Decimal("7.90")}
    assert hand.rake == Decimal("0.40")


def test_unrecognized_payout_is_partial():
    text = EVERLEAF.replace("wins low $ 7.90", "wins low unknown")
    with pytest.raises((FpdbHandPartial, FpdbParseError)):
        read(text)


def test_high_only_payment():
    text = EVERLEAF[: EVERLEAF.index("Hero wins low")]
    text = text.replace("$ 15.80", "$ 31.60")
    hand = read(text)
    assert dict(hand.collectees) == {"Hero": Decimal("31.60")}
    assert hand.rake == Decimal("0.40")
