"""Independent hand and pot counts for Stud8 split outcomes."""

from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy.Hand import Hand, Pot
from fpdb_3_legacy.pot_settlement_evidence import Payment, PotComponents, PotSlice
from fpdb_3_legacy.stud8_showdown_outcomes import stud8_hand_showdown, stud8_showdown, summarize_stud8


def pot(number, board, net, seats, high, low, payments):
    return PotSlice(number, board, net, frozenset(seats), tuple(Payment(*p) for p in payments),
                    PotComponents(frozenset(high), frozenset(low), bool(low)), "synthetic_recorded")


def report(pots, contributions, awards, charges=0, returns=()):
    return stud8_showdown(tuple(Payment(*p) for p in contributions), returns, tuple(Payment(*p) for p in awards),
                          pots=pots, charges=charges)


def test_main_side_and_odd_chip_roll_up_once_per_hand():
    main = pot(0, 0, 101, [1, 2, 3], [1], [3], [(1, 51, "hi"), (3, 50, "low")])
    side = pot(1, 0, 40, [2, 3], [2], [3], [(2, 20, "hi"), (3, 20, "low")])
    awards = [(1, 51, "hi"), (3, 50, "low"), (2, 20, "hi"), (3, 20, "low")]
    result = report((main, side), [(1, 33), (2, 53), (3, 55)], awards)
    assert result.settlement.status == "balanced"
    assert [s.outcomes for s in result.slices] == [
        {1: "high_only", 2: "no_award", 3: "low_only"}, {2: "high_only", 3: "low_only"},
    ]
    assert not any(s.quarters for s in result.slices)
    assert not any(row.scoop for row in result.seats.values())
    counts = summarize_stud8([("room:hand", result, 3)])
    assert counts.opportunities == 1 and counts.counts["stud8_low_only"] == 1
    assert counts.counts["stud8_scoop"] == 0
    changed = replace(side, components=PotComponents(frozenset([3]), frozenset([2]), True),
                      payments=(Payment(3, 20, "hi"), Payment(2, 20, "low")))
    invalid = report((main, changed), [(1, 33), (2, 53), (3, 55)], awards)
    assert invalid.settlement.reason == "component_award_mismatch" and not invalid.seats


@pytest.mark.parametrize(
    ("high", "low", "payments", "scoop", "high_only", "low_only", "quarter", "no_low"),
    [
        ([1], [1], [(1, 51, "hi"), (1, 50, "low")], True, False, False, False, False),
        ([1], [], [(1, 101, "hi")], True, False, False, False, True),
        ([1], [1, 2], [(1, 51, "hi"), (1, 25, "low"), (2, 25, "low")],
         False, False, False, False, False),
        ([2], [1, 2], [(2, 51, "hi"), (1, 25, "low"), (2, 25, "low")],
         False, False, True, True, False),
        ([1, 2], [], [(1, 51, "hi"), (2, 50, "hi")], False, False, False, False, False),
    ],
)
def test_scoop_no_low_ties_and_true_quarter(high, low, payments, scoop, high_only, low_only, quarter, no_low):
    p = pot(0, 0, 101, [1, 2], high, low, payments)
    result = report((p,), [(1, 51), (2, 51)], [(seat, amount) for seat, amount, _ in payments], charges=1)
    row = result.seats[1]
    assert (row.scoop, row.high_only, row.low_only, row.quartered, row.scoop_no_low) == (
        scoop, high_only, low_only, quarter, no_low,
    )


def test_boards_uncontested_missing_components_and_refunds():
    first = pot(0, 1, 50, [1, 2], [1], [1], [(1, 25, "hi"), (1, 25, "low")])
    second = pot(0, 2, 49, [1, 2], [1], [], [(1, 49, "hi")])
    solo = PotSlice(1, 0, 10, frozenset([2]), (Payment(2, 10),))
    result = report((first, second, solo), [(1, 60), (2, 60)], [(1, 99), (2, 10)],
                    charges=1, returns=(Payment(1, 10),))
    assert result.seats[1].scoop and result.seats[1].eligible_slices == 2
    assert result.slices[-1].status == "uncontested"
    assert not result.seats[1].scoop_no_low
    missing = replace(second, components=PotComponents(), source=None)
    unknown = report((first, missing, solo), [(1, 60), (2, 60)], [(1, 99), (2, 10)],
                     charges=1, returns=(Payment(1, 10),))
    assert unknown.seats[1].status == "unknown" and unknown.seats[1].scoop is None
    counts = summarize_stud8([("unknown", unknown, 1)])
    assert counts.opportunities == 0 and counts.excluded == {"unresolved_slice": 1}
    with pytest.raises(ValueError, match="duplicate hand"):
        summarize_stud8([("same", result, 1), ("same", result, 1)])


def test_unresolved_or_unbalanced_ledger_never_creates_a_stat():
    p = pot(0, 0, 100, [1, 2], [1], [], [(1, 100, "hi")])
    missing = report((p,), [(1, 50), (2, 50)], [(1, 100)], charges=None)
    assert not missing.seats and missing.settlement.reason == "undocumented_charges"
    wrong_seat = report((p,), [(1, 50), (2, 50)], [(2, 100)])
    assert not wrong_seat.seats and wrong_seat.settlement.reason == "seat_award_mismatch"
    duplicate = report((p, p), [(1, 100), (2, 100)], [(1, 200)])
    assert not duplicate.seats and duplicate.settlement.reason == "duplicate_pot_board"


def test_native_hand_layers_are_checked_without_mutation():
    hand = Hand.__new__(Hand)
    hand.gametype = {"category": "studhilo"}
    hand.players = [(1, "A", 34), (2, "B", 54), (3, "C", 54)]
    hand.pot = Pot()
    for name, amount in (("A", 34), ("B", 54), ("C", 54)):
        hand.pot.addPlayer(name)
        hand.pot.addMoney(name, Decimal(amount))
    hand.pot.pots = [(Decimal(102), {"A", "B", "C"}), (Decimal(40), {"B", "C"})]
    hand.collected = [("A", 51), ("C", 50), ("B", 20), ("C", 20)]
    main = pot(0, 0, 101, [1, 2, 3], [1], [3], [(1, 51, "hi"), (3, 50, "low")])
    side = pot(1, 0, 40, [2, 3], [2], [3], [(2, 20, "hi"), (3, 20, "low")])
    result = stud8_hand_showdown(hand, scale=1, charges=1, pots=(main, side))
    assert result.settlement.status == "balanced"
    assert result.seats[3].low_only
    wrong = replace(side, eligible=frozenset([1, 2, 3]))
    assert stud8_hand_showdown(hand, scale=1, charges=1, pots=(main, wrong)).settlement.reason == "pot_eligibility_mismatch"
    assert hand.collected == [("A", 51), ("C", 50), ("B", 20), ("C", 20)]
    hand.gametype = {"category": "omahahi"}
    with pytest.raises(ValueError, match="studhilo"):
        stud8_hand_showdown(hand, scale=1, charges=1, pots=(main, side))


def test_mixed_awards_cannot_verify_a_missing_component():
    p = pot(0, 0, 100, [1, 2], [1], [1], [(1, 50, "hi"), (1, 50, "low")])
    result = report((p,), [(1, 50), (2, 50)], [(1, 40, "hi"), (1, 50, "low"), (1, 10)])
    assert result.settlement.status == "insufficient"
    assert not result.seats and result.pots == (p,)
    duplicate = report((p, p), [(1, 100), (2, 100)], [(1, 200)])
    assert duplicate.pots == (p, p) and not duplicate.seats
