"""Synthetic, independently specified controls for #1505 and #1612."""

from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy.Hand import Hand, Pot
from fpdb_3_legacy.pot_settlement_evidence import (
    Payment,
    PotComponents,
    PotSlice,
    classify_slice,
    classify_slices,
    hand_scoop,
    reconcile_hand,
    reconcile_ledger,
)


def split(pot, board, net, eligible, high, low, payments):
    return PotSlice(
        pot,
        board,
        net,
        frozenset(eligible),
        tuple(Payment(*p) for p in payments),
        PotComponents(frozenset(high), frozenset(low), bool(low)),
        "synthetic_recorded_awards",
    )


def side_pots():
    # Independent awards: A takes main high, B side high, C both lows.
    return (
        split(0, 0, 101, [1, 2, 3], [1], [3], [(1, 51, "hi"), (3, 50, "low")]),
        split(1, 0, 40, [2, 3], [2], [3], [(2, 20, "hi"), (3, 20, "low")]),
    )


def test_s15_s16_s17_side_pots_are_seat_and_component_specific():
    pots = side_pots()
    results = classify_slices(pots)
    assert [r.status for r in results] == ["resolved", "resolved"]
    assert results[0].outcomes == {1: "high_only", 2: "no_award", 3: "low_only"}
    assert results[1].outcomes == {2: "high_only", 3: "low_only"}
    assert not any(r.quarters for r in results)
    assert [hand_scoop(pots, s) for s in (1, 2, 3)] == [False, False, False]
    check = reconcile_ledger(
        [Payment(1, 33), Payment(2, 53), Payment(3, 55)],
        [],
        [Payment(1, 51), Payment(2, 20), Payment(3, 50), Payment(3, 20)],
        charges=0,
        declared=141,
        convention="net",
        source="synthetic",
        pots=pots,
    )
    assert (check.status, check.amounts.gross, check.amounts.paid, check.amounts.residual, check.seat_checked) == (
        "balanced",
        141,
        141,
        0,
        True,
    )


def test_change_side_only_does_not_change_main():
    main, side = side_pots()
    changed = replace(
        side,
        components=PotComponents(frozenset([3]), frozenset([2]), True),
        payments=(Payment(3, 20, "hi"), Payment(2, 20, "low")),
    )
    assert classify_slice(main) == classify_slices((main, changed))[0]
    assert classify_slice(changed).outcomes == {2: "low_only", 3: "high_only"}


@pytest.mark.parametrize(
    "high,low,payments,outcomes,quarters",
    [
        ([1], [1], [(1, 51, "hi"), (1, 50, "low")], {1: "scoop", 2: "no_award"}, set()),
        ([1], [], [(1, 101, "hi")], {1: "scoop_no_low", 2: "no_award"}, set()),
        ([1], [1, 2], [(1, 51, "hi"), (1, 25, "low"), (2, 25, "low")], {1: "partial_both", 2: "low_only"}, {2}),
        (
            [1, 2],
            [1, 2],
            [(1, 26, "hi"), (2, 25, "hi"), (1, 25, "low"), (2, 25, "low")],
            {1: "partial_both", 2: "partial_both"},
            set(),
        ),
    ],
)
def test_scoops_ties_and_true_quarters(high, low, payments, outcomes, quarters):
    result = classify_slice(split(0, 0, 101, [1, 2], high, low, payments))
    assert result.status == "resolved"
    assert result.outcomes == outcomes
    assert result.quarters == quarters


def test_tied_high_without_low_is_half_not_quarter():
    result = classify_slice(split(0, 0, 101, [1, 2], [1, 2], [], [(1, 51, "hi"), (2, 50, "hi")]))
    assert result.outcomes == {1: "partial_no_low", 2: "partial_no_low"}
    assert not result.quarters


def test_multiboard_rake_uncontested_and_unknown_components():
    one = split(0, 1, 50, [1, 2], [1], [1], [(1, 25, "hi"), (1, 25, "low")])
    two = split(0, 2, 49, [1, 2], [1], [], [(1, 49, "hi")])
    solo = PotSlice(1, 0, 10, frozenset([2]), (Payment(2, 10),))
    assert hand_scoop((one, two, solo), 1) is True
    assert hand_scoop((one, two, solo), 2) is False
    missing = replace(two, components=replace(two.components, high=None), source=None)
    assert classify_slice(missing).reason == "missing_component_evidence"
    assert hand_scoop((one, missing, solo), 1) is None
    assert classify_slice(solo).status == "uncontested"
    assert hand_scoop((solo,), 2) is None
    check = reconcile_ledger(
        [Payment(1, 55), Payment(2, 55)], [], [Payment(1, 99), Payment(2, 10)], charges=1, pots=(one, two, solo)
    )
    assert check.status == "balanced"


def test_aliases_missing_sides_and_invalid_awards_stay_unresolved():
    main, side = side_pots()
    assert classify_slice(replace(main, payments=(Payment(None, 101),))).reason == "unresolved_seat"
    incomplete = replace(main, components=replace(main.components, low_qualified=None))
    assert classify_slice(incomplete).status == "insufficient"
    assert classify_slice(replace(main, payments=(Payment(1, 101),))).reason == "payment_component_mismatch"
    assert (
        classify_slice(replace(side, payments=(Payment(1, 20, "hi"), Payment(3, 20, "low")))).reason
        == "ineligible_payment"
    )
    assert (
        classify_slice(replace(main, payments=(Payment(1, 50, "hi"), Payment(3, 51, "low")))).reason
        == "component_amount_mismatch"
    )
    with pytest.raises(ValueError, match="duplicate"):
        classify_slices((main, main))


def test_identical_currency_totals_do_not_identify_components():
    high_wins = split(0, 0, 100, [1, 2], [1], [1, 2], [(1, 50, "hi"), (1, 25, "low"), (2, 25, "low")])
    low_wins = split(0, 0, 100, [1, 2], [1, 2], [1], [(1, 25, "hi"), (2, 25, "hi"), (1, 50, "low")])
    first, second = classify_slice(high_wins), classify_slice(low_wins)
    assert first.paid == second.paid == {1: 75, 2: 25}
    assert first.outcomes[2] == "low_only"
    assert second.outcomes[2] == "high_only"
    aggregate = replace(
        high_wins, components=PotComponents(), source=None, payments=(Payment(1, 75), Payment(2, 25))
    )
    assert classify_slice(aggregate).status == "insufficient"


@pytest.mark.parametrize(
    "declared,convention,status",
    [
        (80000, "gross", "totals_balanced"),
        (60000, "net", "totals_balanced"),
        (60000, "gross", "conflicting"),
        (80000, "net", "conflicting"),
    ],
)
def test_gross_net_summary_and_returns(declared, convention, status):
    result = reconcile_ledger(
        [Payment(1, 50000), Payment(2, 30000)],
        [Payment(1, 20000)],
        [Payment(2, 59775)],
        charges=225,
        declared=declared,
        convention=convention,
        source="synthetic_phenom",
    )
    assert result.status == status
    amounts = result.amounts
    assert (amounts.gross, amounts.returned, amounts.paid, amounts.residual) == (80000, 20000, 59775, 0)
    assert not result.seat_checked


def test_duplicate_return_missing_charge_and_next_record_are_isolated():
    def run(returns=(), charges=0, awards=(Payment(2, 80),)):
        return reconcile_ledger([Payment(1, 100), Payment(2, 40)], returns, awards, charges=charges)

    assert run((Payment(1, 20), Payment(1, 40))).status == "totals_balanced"
    assert run((Payment(1, 60), Payment(1, 60))).reason == "ledger_total_mismatch"
    assert run((Payment(1, 60),), charges=None).reason == "undocumented_charges"
    assert run((Payment(1, 60),), awards=()).status == "conflicting"
    assert run((Payment(1, 60),)).status == "totals_balanced"


def test_equal_total_swapped_seats_fails_and_missing_mapping_is_insufficient():
    pots = side_pots()
    contributions = [Payment(1, 33), Payment(2, 53), Payment(3, 55)]
    awards = [Payment(1, 20), Payment(2, 51), Payment(3, 70)]
    assert reconcile_ledger(contributions, [], awards, charges=0, pots=pots).reason == "seat_award_mismatch"
    awards[1] = Payment(None, 51)
    assert reconcile_ledger(contributions, [], awards, charges=0, pots=pots).reason == "unresolved_seat"


def test_repeated_payments_are_preserved_and_solo_excluded():
    hand = Hand.__new__(Hand)
    hand.players = [(1, "A", 200), (2, "B", 200)]
    hand.pot = Pot()
    for name in ("A", "B"):
        hand.pot.addPlayer(name)
        hand.pot.addMoney(name, Decimal("114"))
    hand.pot.addFold("B")
    hand.pot.pots = [(Decimal(228), {"A"})]
    hand.collected = [("A", "114"), ("A", "114")]
    hand.cashOutAmounts = {}
    solo = PotSlice(0, 0, 228, frozenset([1]), (Payment(1, 114), Payment(1, 114)))
    check = reconcile_hand(hand, scale=1, charges=0, pots=(solo,))
    assert (check.status, check.amounts.paid, check.seat_checked) == ("balanced", 228, True)
    assert hand_scoop((solo,), 1) is None
    assert len(hand.collected) == 2


def test_existing_pot_return_is_not_subtracted_twice():
    hand = Hand.__new__(Hand)
    hand.players = [(1, "A", 100), (2, "B", 40)]
    hand.pot = Pot()
    for name, amount in [("A", "100"), ("B", "40")]:
        hand.pot.addPlayer(name)
        hand.pot.addMoney(name, Decimal(amount))
    hand.pot.removeMoney("A", Decimal("60"))
    hand.collected = [("B", "80")]
    hand.cashOutAmounts = {}
    check = reconcile_hand(hand, scale=1, charges=0, declared=80, convention="net", source="synthetic")
    amounts = check.amounts
    assert (check.status, amounts.gross, amounts.returned, amounts.paid) == ("totals_balanced", 140, 60, 80)
    hand.players.append((3, "B", 10))
    assert reconcile_hand(hand, scale=1, charges=0).reason == "unresolved_seat"


def test_house_addition_and_tournament_chips_are_separate():
    result = reconcile_ledger(
        [Payment(1, 40), Payment(2, 40)],
        [],
        [Payment(1, 100)],
        charges=0,
        external=20,
        declared=100,
        convention="net",
        source="synthetic",
    )
    assert (result.status, result.amounts.external, result.amounts.residual) == ("totals_balanced", 20, 0)
    assert reconcile_ledger([Payment(1, 40), Payment(2, 40)], [], [Payment(1, 100)], charges=0).status == "conflicting"


def test_real_hand_pot_layers_and_collection_adapter():
    hand = Hand.__new__(Hand)
    hand.players = [(1, "A", 200), (2, "B", 200), (3, "C", 200)]
    hand.player_exists_cache = set()
    hand.pot = Pot()
    for name, amount in [("A", 33), ("B", 53), ("C", 53)]:
        hand.pot.addPlayer(name)
        hand.pot.addMoney(name, Decimal(amount))
    hand.pot.addCommonMoney("A", Decimal(2))
    hand.collected, hand.collectees, hand.totalcollected = [], {}, Decimal(0)
    hand.totalpot, hand.rake = None, None
    hand.gametype = {"type": "tour"}
    hand.handid = "synthetic"
    for name, amount in [("A", "51"), ("B", "20"), ("C", "50"), ("C", "20")]:
        hand.addCollectPot(name, amount)
    assert Hand.totalPot(hand) == 141
    assert hand.pot.pots == [(Decimal(99), {"A", "B", "C"}), (Decimal(40), {"B", "C"})]
    check = reconcile_hand(
        hand, scale=1, charges=0, declared=141, convention="net", source="synthetic", pots=side_pots()
    )
    assert (check.status, check.seat_checked) == ("balanced", True)
    main, side = side_pots()
    wrong_layer = replace(side, pot=2)
    assert reconcile_hand(hand, scale=1, charges=0, pots=(main, wrong_layer)).reason == "pot_layer_mismatch"
    wrong_eligibility = replace(side, eligible=frozenset([1, 2, 3]))
    assert reconcile_hand(hand, scale=1, charges=0, pots=(main, wrong_eligibility)).reason == "pot_eligibility_mismatch"


def test_native_layer_cannot_omit_a_contender_or_use_invalid_amounts():
    hand = Hand.__new__(Hand)
    hand.players = [(1, "A", 50), (2, "B", 50)]
    hand.pot = Pot()
    for name in ("A", "B"):
        hand.pot.addPlayer(name)
        hand.pot.addMoney(name, Decimal(50))
    hand.pot.pots = [(Decimal(100), {"A", "B"})]
    hand.collected = [("A", "100")]
    hand.cashOutAmounts = {}
    omitted = PotSlice(0, 0, 100, frozenset([1]), (Payment(1, 100),))
    assert reconcile_hand(hand, scale=1, charges=0, pots=(omitted,)).reason == "pot_eligibility_mismatch"
    invalid = replace(omitted, net="invalid")
    assert reconcile_hand(hand, scale=1, charges=0, pots=(invalid,)).status == "conflicting"
    hand.pot.pots = []
    check = reconcile_hand(hand, scale=1, charges=0, pots=(omitted,))
    assert (check.status, check.reason, check.seat_checked) == ("insufficient", "missing_native_pot_layers", False)


def test_refund_must_belong_to_a_contributor_and_totals_alone_are_unverified():
    contributions = [Payment(1, 100)]
    result = reconcile_ledger(contributions, [Payment(2, 40)], [Payment(1, 60)], charges=0)
    assert (result.status, result.reason) == ("conflicting", "seat_refund_mismatch")
    totals = reconcile_ledger(contributions, [Payment(1, 40)], [Payment(1, 60)], charges=0)
    assert (totals.status, totals.seat_checked) == ("totals_balanced", False)


def test_known_seat_payments_do_not_require_known_high_low_components():
    pot = PotSlice(0, 0, 100, frozenset([1, 2]), (Payment(1, 75), Payment(2, 25)))
    assert classify_slice(pot).status == "insufficient"
    result = reconcile_ledger(
        [Payment(1, 50), Payment(2, 50)], [], [Payment(1, 75), Payment(2, 25)], charges=0, pots=(pot,)
    )
    assert (result.status, result.seat_checked) == ("balanced", True)
