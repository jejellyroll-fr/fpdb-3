"""The Graph Viewer legend writes one currency's figure, or no figure at all (#1140).

The corpus hero plays six cash hands across two rooms, one room in dollars and one in
euros, and ``hero_net`` keeps each result in its own currency. The legend used to add
them and label the total with one of the two -- ``Profit: (€): -49.22`` was
``-51.20 USD + 1.98 EUR``, a number in neither currency. Ring Player Stats shows the two
side by side since #1106; the graph may not contradict it.
"""

from __future__ import annotations

import pytest

from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

SIZE = (1280, 800)


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory):
    """One populated database for the whole module: building it costs a couple of seconds."""
    return build_corpus(tmp_path_factory.mktemp("graph-legend"))


@pytest.fixture
def graph(corpus):
    """The Graph Viewer on the corpus, loaded on the hero's whole play."""
    assembly = screens.assemble("graph viewer", corpus)
    assembly.show(*SIZE)
    yield assembly
    screens.close(assembly)


@pytest.fixture
def tourney_graph(corpus):
    """The Tournament Graph Viewer, whose profit legend read the same way."""
    assembly = screens.assemble("tournament graph viewer", corpus)
    assembly.show(*SIZE)
    yield assembly
    screens.close(assembly)


def _profit_entry(assembly) -> str:
    """The legend entry of the profit curve, the one that counts the hands."""
    entries = [entry for entry in (item.name() for item in assembly.page.plot_widget.listDataItems()) if entry.startswith("Hands:")]
    assert len(entries) == 1, f"the profit curve has {len(entries)} legend entries"
    return entries[0]


def _left_label(assembly) -> str:
    return assembly.page.plot_widget.getPlotItem().getAxis("left").labelText


def test_a_population_of_two_currencies_shows_no_total_and_says_why(graph, corpus) -> None:
    """-51.20 USD added to +1.98 EUR is -49.22 of nothing: the legend refuses it."""
    checked = {name for name, box in graph.page.filters.cbCurrencies.items() if box.isChecked()}
    assert {"EUR", "USD"} <= checked, "the corpus no longer mixes two currencies"

    profit = _profit_entry(graph)
    assert "49.22" not in profit, f"the two currencies are still added: {profit!r}"
    assert str(corpus.hero_net["USD"]) not in profit and str(corpus.hero_net["EUR"]) not in profit
    assert "USD" in profit and "EUR" in profit, "the legend names neither of the currencies it refused to add"
    assert "no total" in profit, f"the legend gives no reason for the missing figure: {profit!r}"
    assert _left_label(graph) == "Mixed currencies", "the y axis still claims one currency"
    # Counting hands is not adding money: the hand count stays, as it was.
    assert profit.startswith("Hands: 6 | ")


def test_a_population_of_one_currency_still_shows_its_figure(graph) -> None:
    """One currency keeps its amount, with that currency's own symbol."""
    screens.select_currency(graph.page.filters, "USD")
    screens.reload(graph)

    profit = _profit_entry(graph)
    assert "-$51.20" in profit, f"the dollars lost their figure: {profit!r}"
    assert "USD" not in profit, "the symbol is enough, the code is not written next to it"
    assert _left_label(graph) == "$"


def test_the_tournament_graph_labels_its_profit_with_its_own_currency(tourney_graph) -> None:
    """The corpus pays both of the hero's tournaments in dollars.

    The axis and the legend used to take the first currency the filter offered -- euros,
    for the room the hero's cash hands are also played in -- and labelled dollars with it.
    """
    entry = next(
        item.name() for item in tourney_graph.page.plot_widget.listDataItems() if item.name().startswith("Tournaments:")
    )
    assert entry == "Tournaments: 2 | Profit: +$21.50"
    assert _left_label(tourney_graph) == "$"
