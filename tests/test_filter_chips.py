"""Chips for the applied filters (#951)."""

from __future__ import annotations

from fpdb_3_legacy.filter_chips import period_chip, range_chip, selection_chip

OFFERED = [("EUR", "Euro"), ("USD", "US Dollar"), ("play", "Play Money")]


def test_everything_offered_selected_has_no_chip() -> None:
    assert selection_chip("currencies", "Currency", OFFERED, {"EUR", "USD", "play"}) is None
    assert selection_chip("currencies", "Currency", [], set()) is None


def test_one_value_is_named_and_several_are_counted_with_a_full_tooltip() -> None:
    one = selection_chip("currencies", "Currency", OFFERED, {"EUR"})
    assert one is not None and one.text == "Currency: Euro"
    two = selection_chip("currencies", "Currency", OFFERED, {"EUR", "USD"})
    assert two is not None and two.text == "Currency: 2 selected"
    assert two.tooltip == "Euro\nUS Dollar"


def test_nothing_selected_is_shown_as_none_never_as_all() -> None:
    none = selection_chip("currencies", "Currency", OFFERED, set())
    assert none is not None and none.text == "Currency: none"


def test_values_not_offered_do_not_count() -> None:
    chip = selection_chip("currencies", "Currency", OFFERED[:2], {"EUR", "play"})
    assert chip is not None and chip.text == "Currency: Euro"


def test_period_and_range() -> None:
    assert period_chip("All history", is_default=True) is None
    assert period_chip("Last 7 days", is_default=False).text == "Period: Last 7 days"
    custom = period_chip("Custom", is_default=False, custom_range="2025-01-01 → 2025-02-01")
    assert custom is not None and "2025-02-01" in custom.text
    assert range_chip("seats", "Players", 2, 10, (2, 10)) is None
    assert range_chip("seats", "Players", 2, 6, (2, 10)).text == "Players: 2–6"
    assert range_chip("seats", "Players", 6, 6, (2, 10)).text == "Players: 6"
