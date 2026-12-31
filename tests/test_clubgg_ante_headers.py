"""Synthetic ClubGG exports with antes in the header."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


@pytest.mark.parametrize("tournament", [False, True])
def test_clubgg_ante_header(legacy_config, tournament):
    source = history("ClubGG", 91001)
    if tournament:
        source = source.replace(
            "Hold'em No Limit ($0.05/$0.10 USD)",
            "Tournament #123456789, $5.50+$0.50 USD Hold'em No Limit - Level (0.05/0.10 - Ante 0.01)",
        )
    else:
        source = source.replace("($0.05/$0.10 USD)", "($0.05/$0.10 - Ante $0.01 USD)")
    source = source.replace(
        "Aster: posts small blind",
        "Aster: posts the ante $0.01\nBeryl: posts the ante $0.01\nAster: posts small blind",
    )
    source = source.replace("$0.10 from pot", "$0.12 from pot").replace(
        "Total pot $0.10", "Total pot $0.12"
    ).replace("collected ($0.10)", "collected ($0.12)")
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert hand.gametype["type"] == ("tour" if tournament else "ring")
    assert hand.totalpot == Decimal("0.12")
    assert len(hand.actions["BLINDSANTES"]) == 4
    assert hand.sitename == "ClubGG"


def test_clubgg_conflicting_currency_is_not_normalized(legacy_config):
    source = history("ClubGG", 91002).replace(
        "($0.05/$0.10 USD)", "(¥0.05/¥0.10 - Ante ¥0.01 USD)"
    )
    with pytest.raises(FpdbParseError):
        PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
