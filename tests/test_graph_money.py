"""What a profit graph may write next to a money curve (#1140).

One currency: its figure, with its own symbol. Several: no figure at all, and the
currencies named, because a running total over dollars and euros is in neither.
"""

from __future__ import annotations

from fpdb_3_legacy import graph_money


def test_one_currency_keeps_its_figure_and_its_symbol() -> None:
    codes = graph_money.population_currencies(["USD", "USD", "USD"])
    assert codes == ("USD",)
    assert graph_money.money_figure(-51.20, codes) == "-$51.20"
    assert graph_money.axis_label(codes) == "$"


def test_two_currencies_get_no_figure_and_the_reason() -> None:
    codes = graph_money.population_currencies(["USD", "USD", "EUR"])
    assert codes == ("EUR", "USD"), "the codes are sorted, so the legend reads the same twice"
    figure = graph_money.money_figure(-49.22, codes)
    assert "49.22" not in figure, f"dollars and euros were added: {figure!r}"
    assert "no total" in figure
    assert "EUR" in figure and "USD" in figure
    assert graph_money.axis_label(codes) == "Mixed currencies"


def test_a_row_without_a_currency_is_never_added_to_a_real_one() -> None:
    """The rule Ring Player Stats follows (#1106): a blank is a currency of its own."""
    codes = graph_money.population_currencies(["USD", None, ""])
    assert codes == ("", "USD")
    assert "no total" in graph_money.money_figure(10.0, codes)


def test_a_population_with_no_currency_writes_the_number_alone() -> None:
    codes = graph_money.population_currencies([None])
    assert codes == ("",)
    assert graph_money.money_figure(1.5, codes) == "+1.50"
    assert graph_money.axis_label(codes) == "", "no symbol is invented for an unknown currency"


def test_big_blinds_are_one_unit_whatever_the_currency() -> None:
    """A profit in big blinds crosses currencies honestly, so it is still summed."""
    codes = graph_money.population_currencies(["USD", "EUR"])
    assert graph_money.money_figure(12.5, codes, big_blinds=True) == "12.50 BB"
    assert graph_money.axis_label(codes, big_blinds=True) == "BB"
