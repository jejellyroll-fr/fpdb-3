"""Synthetic chip records for short bring-ins and split tournament pots.

These are settlement controls, separate from native parser certification.
Entry fees and prizes are deliberately absent from the chip records.
"""

from decimal import Decimal

from fpdb_3_legacy.Hand import Hand, Pot
from fpdb_3_legacy.pot_settlement_evidence import (
    Payment,
    PotComponents,
    PotSlice,
    classify_slices,
    reconcile_hand,
    reconcile_ledger,
)

# Independently specified source records, in integer tournament chips.
# Seat 1 brings in short for 11. Seat 2 commits 140, seat 3 calls 100.
# The unmatched 40 is returned to seat 2.
SOURCE_CONTRIBUTIONS = (Payment(1, 11), Payment(2, 140), Payment(3, 100))
SOURCE_RETURNS = (Payment(2, 40),)
SOURCE_AWARDS = (Payment(1, 17), Payment(2, 16), Payment(2, 89), Payment(3, 89))
SOURCE_POTS = (
    PotSlice(
        0,
        0,
        33,
        frozenset((1, 2, 3)),
        (Payment(1, 17, "hi"), Payment(2, 16, "low")),
        PotComponents(frozenset((1,)), frozenset((2,)), True),
        "synthetic_source",
    ),
    PotSlice(
        1,
        0,
        178,
        frozenset((2, 3)),
        (Payment(2, 89, "hi"), Payment(3, 89, "low")),
        PotComponents(frozenset((2,)), frozenset((3,)), True),
        "synthetic_source",
    ),
)


def test_short_bring_in_odd_main_and_split_side_are_independent():
    source = reconcile_ledger(
        SOURCE_CONTRIBUTIONS,
        SOURCE_RETURNS,
        SOURCE_AWARDS,
        charges=0,
        declared=211,
        convention="net",
        source="synthetic_source",
        pots=SOURCE_POTS,
    )
    assert (source.status, source.seat_checked) == ("balanced", True)
    assert (source.amounts.gross, source.amounts.returned, source.amounts.paid) == (251, 40, 211)
    results = classify_slices(SOURCE_POTS)
    assert [r.outcomes for r in results] == [
        {1: "high_only", 2: "low_only", 3: "no_award"},
        {2: "high_only", 3: "low_only"},
    ]

    hand = Hand.__new__(Hand)
    hand.players = [(1, "A", 11), (2, "B", 140), (3, "C", 100)]
    hand.player_exists_cache = set()
    hand.pot = Pot()
    for name, amount in (("A", 11), ("B", 140), ("C", 100)):
        hand.pot.addPlayer(name)
        hand.pot.addMoney(name, Decimal(amount))
    hand.pot.removeMoney("B", Decimal(40))
    hand.collected, hand.collectees, hand.totalcollected = [], {}, Decimal(0)
    hand.totalpot, hand.rake = None, None
    hand.gametype = {"type": "tour"}
    hand.handid = "synthetic"
    for name, amount in (("A", "17"), ("B", "16"), ("B", "89"), ("C", "89")):
        hand.addCollectPot(name, amount)
    assert Hand.totalPot(hand) == 211
    assert hand.pot.pots == [
        (Decimal(33), {"A", "B", "C"}),
        (Decimal(178), {"B", "C"}),
    ]
    assert reconcile_hand(hand, scale=1, charges=0, pots=SOURCE_POTS).status == "balanced"
    assert len(hand.collected) == 4

    # Moving one chip preserves the total while breaking seat attribution.
    hand.collected = [("A", "17"), ("B", "16"), ("B", "88"), ("C", "90")]
    assert reconcile_hand(hand, scale=1, charges=0, pots=SOURCE_POTS).reason == "seat_award_mismatch"
    hand.collected = [("A", "17"), ("B", "16"), ("B", "89"), ("C", "89")]
    hand.players = [(1, "A", 11), (2, "B", 140)]
    assert reconcile_hand(hand, scale=1, charges=0, pots=SOURCE_POTS).reason == "unresolved_seat"


def test_duplicate_return_and_unresolved_award_are_not_balanced():
    duplicated = reconcile_ledger(
        SOURCE_CONTRIBUTIONS,
        SOURCE_RETURNS * 2,
        SOURCE_AWARDS,
        charges=0,
        pots=SOURCE_POTS,
    )
    assert (duplicated.status, duplicated.reason) == ("conflicting", "ledger_total_mismatch")
    unknown = reconcile_ledger(
        SOURCE_CONTRIBUTIONS,
        SOURCE_RETURNS,
        (*SOURCE_AWARDS[:-1], Payment(None, 89)),
        charges=0,
        pots=SOURCE_POTS,
    )
    assert (unknown.status, unknown.reason) == ("insufficient", "unresolved_seat")
