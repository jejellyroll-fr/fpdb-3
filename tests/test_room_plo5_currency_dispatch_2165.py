"""Explicit room identity must survive PLO5 and INR header dispatch."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceReason
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_mpl_suprema_matrix_2165 import _sample


@pytest.mark.parametrize("room", ["MPLPoker", "SupremaPoker"])
@pytest.mark.parametrize("currency,symbol", [("USD", "$"), ("EUR", "€"), ("INR", "₹")])
def test_plo5_explicit_room_currency(legacy_config, room, currency, symbol):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(_sample(room, 1001, currency, symbol, True))
    assert (hand.sitename, hand.gametype["category"], hand.gametype["currency"]) == (room, "5_omahahi", currency)
    assert hand.source_provenance.reason == SourceReason.EXPLICIT
    assert not hand.source_provenance.resolved
