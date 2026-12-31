"""Ring Player Stats never adds dollars to euros.

A hero profile spanning a room that plays in USD and one that plays in EUR used to show
its Net Profit as the sum of both, labelled EUR: -51.20 USD + 1.98 EUR became "-€49.22".
The positions and the starting-hand grid had the same sum, and the positions also dropped
every row of a position but the last one the query returned.
"""

from __future__ import annotations

import pytest

from fpdb_3_legacy.localized_formats import format_currency
from fpdb_3_legacy.ring_stats import _sum_hand_rows, money
from fpdb_3_legacy.ring_stats.controller import RingStatsController

KPI_COLUMNS = ["n", "net", "vpip", "pfr", "pf3", "aggfac", "currency"]


def test_add_by_currency_keeps_each_currency_apart() -> None:
    totals: dict[str, float] = {}
    money.add_by_currency(totals, "USD", -97.0)
    money.add_by_currency(totals, "USD", 45.8)
    money.add_by_currency(totals, "EUR", 1.98)
    money.add_by_currency(totals, "EUR", None)  # no amount adds nothing
    money.add_by_currency(totals, None, 3.0)  # no currency is never merged into another

    assert totals == {"USD": pytest.approx(-51.2), "EUR": 1.98, money.NO_CURRENCY: 3.0}


def test_single_currency_only_names_one() -> None:
    assert money.single_currency({"USD": 1.0}) == "USD"
    assert money.single_currency({"USD": 1.0, "EUR": 2.0}) is None
    assert money.single_currency({}) is None


def test_format_by_currency_writes_one_signed_amount_per_currency() -> None:
    text = money.format_by_currency({"EUR": 1.98, "USD": -51.2})

    # Largest result first, each with its own symbol and sign.
    assert text == f"{format_currency(-51.2, 'USD')} · {format_currency(1.98, 'EUR', show_plus=True)}"
    assert money.format_by_currency({}) == format_currency(0.0, "EUR")


@pytest.mark.parametrize(
    ("totals", "expected"),
    [
        ({"USD": 5.0, "EUR": 2.0}, "green"),
        ({"USD": -5.0, "EUR": -2.0}, "red"),
        ({"USD": -51.2, "EUR": 1.98}, "normal"),
        ({"USD": 0.001}, "normal"),  # rounds to nothing shown
        ({}, "normal"),
    ],
)
def test_tone_follows_every_currency(totals: dict[str, float], expected: str) -> None:
    assert money.tone(totals) == expected


def test_net_totals_reads_the_old_single_currency_pair_too() -> None:
    assert money.net_totals({"net": 250.5, "currency": "USD"}) == {"USD": 250.5}
    assert money.net_totals({"net": None, "net_by_currency": {"USD": -1.0, "EUR": 2.0}}) == {"USD": -1.0, "EUR": 2.0}
    assert money.net_totals({"net": None}) == {}


def test_dashboard_kpis_never_add_dollars_to_euros() -> None:
    """The corpus' hero: three USD rows on PokerStars, two EUR rows on Winamax."""
    result = [
        (2, -97.0, 100.0, 100.0, 0.0, 0.0, "USD"),
        (1, 37.0, 100.0, 100.0, 0.0, 1.0, "USD"),
        (1, 8.8, 100.0, 100.0, 0.0, 1.0, "USD"),
        (1, 2.0, 0.0, 0.0, 0.0, 0.0, "EUR"),
        (1, -0.02, 100.0, 0.0, 0.0, 0.0, "EUR"),
    ]

    stats = RingStatsController._calculate_dashboard_kpis(object(), result, KPI_COLUMNS)

    assert stats["hands"] == 6
    assert stats["net_by_currency"] == {"USD": pytest.approx(-51.2), "EUR": pytest.approx(1.98)}
    # No single total, and no currency claimed for the mix: -49.22 "EUR" was the bug.
    assert stats["net"] is None
    assert stats["currency"] == ""


def test_dashboard_kpis_of_one_currency_keep_their_total() -> None:
    result = [(10, 125.0, 20.0, 15.0, 5.0, 2.0, "USD"), (30, -25.0, 40.0, 25.0, 10.0, 4.0, "USD")]

    stats = RingStatsController._calculate_dashboard_kpis(object(), result, KPI_COLUMNS)

    assert stats["net"] == 100.0
    assert stats["currency"] == "USD"
    assert stats["net_by_currency"] == {"USD": 100.0}


POSITION_COLUMNS = ["plposition", "n", "vpip", "pfr", "net", "currency",
                    "vpip_hits", "vpip_chances", "vpip_covered", "pfr_hits", "pfr_chances", "pfr_covered"]


def test_positions_add_up_every_row_of_a_position() -> None:
    """The query splits a position by game and stake; the small blind came back twice."""
    result = [
        # This fixture has one known opportunity per hand for each metric.
        ("0", 2, 100.0, 100.0, -97.0, "USD", 2, 2, 2, 2, 2, 2),
        ("S", 1, 100.0, 100.0, 37.0, "USD", 1, 1, 1, 1, 1, 1),
        ("S", 3, 0.0, 0.0, 8.8, "USD", 0, 3, 3, 0, 3, 3),
        ("B", 1, 0.0, 0.0, 2.0, "EUR", 0, 1, 1, 0, 1, 1),
        ("BB", 1, 100.0, 0.0, 1.0, "EUR", 1, 1, 1, 0, 1, 1),
    ]

    positions = RingStatsController._aggregate_positions(result, POSITION_COLUMNS)

    assert set(positions) == {"Btn", "SB", "BB"}
    small_blind = positions["SB"]
    assert small_blind["n"] == 4
    assert small_blind["net"] == pytest.approx(45.8)  # it showed +8.8: the last row only
    assert small_blind["currency"] == "USD"
    assert small_blind["vpip"] == pytest.approx(25.0)  # 1 of 4 known opportunities
    assert positions["BB"]["net"] == 3.0
    assert positions["BB"]["vpip"] == 50.0


def test_a_position_played_in_two_currencies_keeps_both() -> None:
    result = [("0", 1, 100.0, 100.0, -10.0, "USD"), ("0", 1, 100.0, 100.0, 4.0, "EUR")]

    button = RingStatsController._aggregate_positions(result, POSITION_COLUMNS)["Btn"]

    assert button["net"] is None
    assert button["currency"] == ""
    assert button["net_by_currency"] == {"USD": -10.0, "EUR": 4.0}


def test_positions_need_their_position_column() -> None:
    assert not RingStatsController._aggregate_positions([("x",)], ["vpip"])


def test_starting_hands_keep_their_net_per_currency() -> None:
    rows = [
        {"hand": "AKs", "n": 1.0, "net": -97.0, "vpip": 100.0, "currency": "USD"},
        {"hand": "AKs", "n": 1.0, "net": 12.0, "vpip": 100.0, "currency": "EUR"},
        {"hand": "AA", "n": 1.0, "net": 8.8, "vpip": 100.0, "currency": "USD"},
        {"hand": "AA", "n": 2.0, "net": 1.2, "vpip": 50.0, "currency": "USD"},
    ]

    stats = _sum_hand_rows(rows)

    assert stats["AKs"]["n"] == 2.0
    assert stats["AKs"]["net"] is None
    assert stats["AKs"]["net_by_currency"] == {"USD": -97.0, "EUR": 12.0}
    assert stats["AA"]["net"] == pytest.approx(10.0)
    assert stats["AA"]["net_by_currency"] == {"USD": pytest.approx(10.0)}
    assert stats["AA"]["vpip"] == pytest.approx(200 / 3)
