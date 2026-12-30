"""Betfair blind debit controls for the regression audit."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.BetfairToFpdb import Betfair


@pytest.mark.parametrize(
    ("lines", "expected_cents"),
    [
        pytest.param("Small posts small blind [$0.10]\nBig posts big blind [$0.20]", 30, id="BF-00"),
        pytest.param(
            "Small posts small blind [$0.10]\nBig posts big blind [$0.20]\nThird posts big blind + dead [$0.30]",
            60,
            id="BF-01",
        ),
        pytest.param(
            "Small posts small blind [$0.10]\nBig posts big blind [$0.20]\nThird posts small blind [$0.10]",
            40,
            id="BF-02",
        ),
    ],
)
def test_blind_debits(lines, expected_cents):
    class RecordingHand:
        players = [(1, "Small"), (2, "Big"), (3, "Third")]
        handText = lines

        def __init__(self):
            self.posts = []

        def addBlind(self, name, kind, amount):
            if name is not None:
                self.posts.append((name, kind, Decimal(amount)))

    parser = Betfair.__new__(Betfair)
    hand = RecordingHand()
    parser.compilePlayerRegexs(hand)
    parser.readBlinds(hand)
    assert sum((amount for _, _, amount in hand.posts), Decimal(0)) * 100 == expected_cents
