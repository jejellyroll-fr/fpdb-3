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
    entries = [
        entry
        for entry in (item.name() for item in assembly.page.plot_widget.listDataItems())
        if entry.startswith("Hands:")
    ]
    assert len(entries) == 1, f"the profit curve has {len(entries)} legend entries"
    return entries[0]


def _left_label(assembly) -> str:
    return assembly.page.plot_widget.getPlotItem().getAxis("left").labelText


def _mixed_currency_note(plot_widget) -> str:
    import pyqtgraph as pg

    return "\n".join(
        item.textItem.toPlainText() for item in plot_widget.getPlotItem().items if isinstance(item, pg.TextItem)
    )


def test_a_population_of_two_currencies_hides_every_money_curve_and_says_why(graph) -> None:
    """-51.20 USD added to +1.98 EUR is -49.22 of nothing: no curve may draw it."""
    checked = {name for name, box in graph.page.filters.cbCurrencies.items() if box.isChecked()}
    assert {"EUR", "USD"} <= checked, "the corpus no longer mixes two currencies"

    assert graph.page.plot_widget.listDataItems() == [], "a mixed-currency money curve is still being plotted"
    note = _mixed_currency_note(graph.page.plot_widget)
    assert "6 hands" in note
    assert "Profit curves hidden: mixed currencies" in note
    assert _left_label(graph) == "Mixed currencies", "the y axis still claims one currency"


def test_switching_back_to_mixed_currencies_clears_the_single_currency_curve(graph) -> None:
    screens.select_currency(graph.page.filters, "USD")
    screens.reload(graph)
    assert _profit_entry(graph).startswith("Hands: 4 | ")

    graph.page.filters.cbCurrencies["EUR"].setChecked(True)
    screens.reload(graph)

    assert graph.page.plot_widget.listDataItems() == [], "the old USD curve stayed after switching to mixed currencies"
    assert "Profit curves hidden: mixed currencies" in _mixed_currency_note(graph.page.plot_widget)


def test_a_population_of_one_currency_still_shows_its_figure(graph) -> None:
    """One currency keeps its amount, with that currency's own symbol."""
    screens.select_currency(graph.page.filters, "USD")
    screens.reload(graph)

    profit = _profit_entry(graph)
    assert "-$51.20" in profit, f"the dollars lost their figure: {profit!r}"
    assert "USD" not in profit, "the symbol is enough, the code is not written next to it"
    assert _left_label(graph) == "$"


def test_the_tournament_graph_labels_its_profit_with_its_own_currency(tourney_graph) -> None:
    """The known tournament profit is in dollars.

    The axis and the legend used to take the first currency the filter offered -- euros,
    for the room the hero's cash hands are also played in -- and labelled dollars with it.
    """
    entry = next(
        item.name() for item in tourney_graph.page.plot_widget.listDataItems() if item.name().startswith("Tournaments:")
    )
    # Only the tournament with a known prize contributes to the curve.
    assert entry == "Tournaments: 1 | Profit: +$34.00"
    assert _left_label(tourney_graph) == "$"


def test_the_tournament_graph_hides_a_mixed_currency_profit_curve(tourney_graph, monkeypatch) -> None:
    page = tourney_graph.page
    monkeypatch.setattr(page, "getData", lambda *_args: ([0.0, -51.20, -49.22], ("EUR", "USD")))
    page.chipev_curves = []

    page.generateGraph(None)

    assert page.plot_widget.listDataItems() == [], "the tournament viewer plotted a mixed-currency total"
    assert _left_label(tourney_graph) == "Mixed currencies"
    assert "Profit curves hidden: mixed currencies" in _mixed_currency_note(page.plot_widget)
