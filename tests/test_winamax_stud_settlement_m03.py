"""Independent source-led checks for the Winamax Stud8 fold settlement."""

from decimal import Decimal
from pathlib import Path

import pytest
from test_winamax_blind_accounting_1591 import Config

from fpdb_3_legacy.native_winamax_awards import reconcile_winamax_stud_fold
from fpdb_3_legacy.pot_settlement_evidence import Payment, PotComponents, PotSlice
from fpdb_3_legacy.stud8_showdown_outcomes import stud8_hand_showdown, stud8_showdown, summarize_stud8
from fpdb_3_legacy.WinamaxToFpdb import Winamax

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt"
)


def test_m03_fold_preserves_native_lines_without_allocating_the_return():
    result = reconcile_winamax_stud_fold(SOURCE.read_text(encoding="utf-8"))
    assert result.status == "reconciled_unknown_components"
    assert (result.gross, result.returned, result.contested, result.rake, result.net) == (23000, 5000, 18000, 200, 17800)
    assert result.winner_seat == 2
    assert [(line.seat, line.amount, line.side) for line in result.lines] == [(2, 11400, "HI"), (2, 11400, "LO")]
    assert result.components is None
    assert result.seat_gross == ((1, 9000), (2, 14000))


def test_parser_keeps_economic_award_aggregate_without_assigning_return_to_a_side():
    (hand,) = Winamax(config=Config(), in_path=str(SOURCE), autostart=True).getProcessedHands()
    assert [(name, Decimal(amount)) for name, amount in hand.collected] == [("Player0", Decimal("178"))]
    assert hand.pot.returned["Player0"] == Decimal("50.00")
    assert [(line.seat, line.amount, line.side) for line in reconcile_winamax_stud_fold(hand.handText).lines] == [
        (2, 11400, "HI"), (2, 11400, "LO"),
    ]


def test_fold_is_not_a_showdown_but_verified_components_are_counted():
    (hand,) = Winamax(config=Config(), in_path=str(SOURCE), autostart=True).getProcessedHands()
    uncontested = PotSlice(1, 1, 17800, frozenset({2}), (Payment(2, 17800),))
    fold = stud8_hand_showdown(hand, scale=100, charges=200, pots=[uncontested])
    counts = summarize_stud8([("fold", fold, 2)])
    assert counts.opportunities == 0
    assert not any(counts.counts.values())
    split = PotSlice(
        1, 1, 17800, frozenset({1, 2}), (Payment(1, 8900, "hi"), Payment(2, 8900, "low")),
        PotComponents(frozenset({1}), frozenset({2}), True), "native_test",
    )
    showdown = stud8_showdown([Payment(1, 9000), Payment(2, 9000)], [],
                             list(split.payments), pots=[split], charges=200)
    assert showdown.seats[1].high_only is True
    assert showdown.seats[2].low_only is True


@pytest.mark.parametrize(
    ("before", "after", "status"),
    [
        ("pot(LO)", "pot(HI)", "conflicting"),
        ("from pot(LO)", "from pot(HI)", "conflicting"),
        ("Rake 2€", "Rake 3€", "conflicting"),
        ("bets 50€", "bets 49€", "conflicting"),
        ("calls 50€", "calls 49€", "conflicting"),
        ("folds", "calls 50€", "insufficient"),
        ("folds", "checks", "insufficient"),
        ("*** 6th STREET ***", "*** missing STREET ***", "insufficient"),
        ("Total pot 228€", "Total pot 227€", "conflicting"),
        ("collected 114€ from pot(LO)", "collected 113.99€ from pot(LO)", "conflicting"),
    ],
)
def test_m03_rejects_changed_or_incomplete_evidence(before, after, status):
    source = SOURCE.read_text(encoding="utf-8")
    assert before in source
    assert reconcile_winamax_stud_fold(source.replace(before, after)).status == status
