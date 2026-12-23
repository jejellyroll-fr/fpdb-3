"""The study panels' own colours follow a live theme switch (#1335).

A study only builds the panels it declares, so the whole-screen sweep of
``test_research_label_contrast.py`` never sees all of them. Each panel is switched
here on its own, with data on screen: its caption, the ground it plots on and the
bars and cells it paints from the theme's palette.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pyqtgraph as pg
import pytest
from PySide6.QtWidgets import QLabel

from fpdb_3_legacy.analytics_query import QueryRow
from fpdb_3_legacy.color_contrast import GRAPHIC_MIN, TEXT_MIN, contrast_ratio, theme_ink
from fpdb_3_legacy.GuiDrillDown import SourceHandsPane
from fpdb_3_legacy.GuiResearchDistributions import DistributionChartWidget
from fpdb_3_legacy.GuiResearchHandStrength import HandStrengthChartWidget
from fpdb_3_legacy.GuiResearchMatrices import MatrixHeatmapWidget
from fpdb_3_legacy.GuiResearchViews import RangeGridWidget
from fpdb_3_legacy.hand_state_composition import CategoryCount, Composition
from fpdb_3_legacy.research_distributions import build_distribution
from fpdb_3_legacy.research_hand_strength import build_hand_strength
from fpdb_3_legacy.research_matrices import build_matrix
from fpdb_3_legacy.ring_stats.styles import get_theme_palette
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app
from tests.qt.test_ring_stats_range_explorer import _matrix as range_matrix

pytestmark = pytest.mark.qt

DARK, LIGHT = "dark_teal.xml", "light_blue.xml"
DIRECTIONS = pytest.mark.parametrize(("start", "other"), [(DARK, LIGHT), (LIGHT, DARK)])
OWN_COLOUR = re.compile(r"(?<!-)color:\s*(#[0-9a-fA-F]{6})")


@pytest.fixture(autouse=True)
def _restored_application():
    with application_state():
        yield


def _result(rows: list[QueryRow]) -> SimpleNamespace:
    return SimpleNamespace(rows=rows, compiled=SimpleNamespace(metric="opportunities"))


def _response(count: int, response: str):
    return build_distribution(_result([QueryRow({"response": response}, count, 0, count, "count")]), "response")


def _hand_strength(total: int, classified: int):
    rows = (CategoryCount("flush_draw", "flush draw", 3, 5000, False),)
    return build_hand_strength(
        Composition(
            dimension="draw",
            label="Draw",
            total=total,
            classified=classified,
            unclassified=total - classified,
            rows=rows,
            kind="multi",
            min_sample=2,
        )
    )


def _positions(count: int):
    return build_matrix(
        _result([QueryRow({"position": 0, "opponent_position": 1}, count, count, count, "count")]),
        ("position", "opponent_position"),
    )


def _assert_captions_follow(widget) -> None:
    expected = theme_ink(get_theme_palette(), "muted_text")
    inks = {
        label.text(): OWN_COLOUR.search(label.styleSheet()).group(1)
        for label in widget.findChildren(QLabel)
        if OWN_COLOUR.search(label.styleSheet())
    }
    assert inks, "the panel declares no caption ink: nothing was checked"
    assert set(inks.values()) == {expected}, inks


def _bar_colours(plot) -> list[str]:
    drawn = [item for item in plot.getPlotItem().items if isinstance(item, pg.BarGraphItem)]
    for bars in drawn:
        assert pg.mkBrush(bars.opts["brush"]).color() == pg.mkPen(bars.opts["pen"]).color()
    return [pg.mkBrush(bars.opts["brush"]).color().name() for bars in drawn]


def _assert_plot_follows(plot, roles: list[str]) -> None:
    """The plot paints the theme's colours, and its bars stand out from their ground."""
    palette = get_theme_palette()
    ground = plot.backgroundBrush().color().name()
    colours = _bar_colours(plot)
    assert ground == palette["sidebar"].lower()
    assert colours == [theme_ink(palette, role).lower() for role in roles]
    ratios = {colour: round(contrast_ratio(colour, ground), 2) for colour in colours}
    assert all(ratio >= GRAPHIC_MIN for ratio in ratios.values()), f"bars on {ground}: {ratios}"


@DIRECTIONS
def test_the_source_hands_captions_follow(qtbot, start, other) -> None:
    switch_theme_like_the_app(start)
    pane = SourceHandsPane(None)
    qtbot.addWidget(pane)
    note = pane.note_label.text()

    for target in (other, start, start):
        switch_theme_like_the_app(target)
        _assert_captions_follow(pane)
        assert pane.note_label.text() == note


@DIRECTIONS
def test_the_distribution_chart_follows_and_keeps_its_data(qtbot, start, other) -> None:
    switch_theme_like_the_app(start)
    chart = DistributionChartWidget()
    qtbot.addWidget(chart)
    switch_theme_like_the_app(start)
    assert chart.summary_label.text() == "No distribution loaded"

    chart.set_comparison(_response(3, "fold"), _response(1, "call"))
    chart.plot.setYRange(0, 40, padding=0)  # The reader zoomed in.
    legend, bins, zoom = chart.summary_label.text(), chart._bins, chart.plot.viewRange()

    for target in (other, start, start):
        switch_theme_like_the_app(target)
        _assert_captions_follow(chart)
        _assert_plot_follows(chart.plot, ["accent", "graph_ev"])
        palette = get_theme_palette()
        for role in ("accent", "graph_ev"):
            assert theme_ink(palette, role) in chart.summary_label.text(), "the legend names another colour than the bars"
        assert (chart._bins, chart.plot.viewRange()) == (bins, zoom)
    assert chart.summary_label.text() == legend

    chart.set_series(_response(3, "fold"))
    switch_theme_like_the_app(other)
    _assert_plot_follows(chart.plot, ["accent"])

    chart.clear_distribution()
    switch_theme_like_the_app(start)
    _assert_plot_follows(chart.plot, [])
    assert chart.summary_label.text() == "No distribution loaded"


@DIRECTIONS
def test_the_hand_strength_chart_follows_and_keeps_its_data(qtbot, start, other) -> None:
    switch_theme_like_the_app(start)
    chart = HandStrengthChartWidget()
    qtbot.addWidget(chart)
    chart.set_distribution(_hand_strength(10, 6), _hand_strength(20, 6))
    chart.plot.setXRange(0, 40, padding=0)
    coverage, zoom = chart.coverage_label.text(), chart.plot.viewRange()

    for target in (other, start, start):
        switch_theme_like_the_app(target)
        _assert_captions_follow(chart)
        _assert_plot_follows(chart.plot, ["accent", "graph_ev"])
        assert (chart.coverage_label.text(), chart.plot.viewRange()) == (coverage, zoom)

    # No Hero bar is drawn without a classified decision: Field keeps its own colour.
    chart.set_distribution(_hand_strength(10, 0), _hand_strength(20, 6))
    switch_theme_like_the_app(other)
    _assert_plot_follows(chart.plot, ["graph_ev"])

    chart.clear_distribution()
    switch_theme_like_the_app(start)
    _assert_plot_follows(chart.plot, [])


@DIRECTIONS
def test_the_matrix_caption_follows_and_the_selection_stays(qtbot, start, other) -> None:
    switch_theme_like_the_app(start)
    heatmap = MatrixHeatmapWidget()
    qtbot.addWidget(heatmap)
    heatmap.set_comparison(_positions(12), _positions(5))
    heatmap.table.setCurrentCell(0, 0)
    text = heatmap.table.item(0, 0).text()

    for target in (other, start, start):
        switch_theme_like_the_app(target)
        _assert_captions_follow(heatmap)
        assert [item.text() for item in heatmap.table.selectedItems()] == [text]


@DIRECTIONS
def test_the_range_grid_is_painted_like_one_opened_under_the_theme(qtbot, start, other) -> None:
    """Every cell carries a ground from the palette, coloured, bare or not drawn yet."""

    def styles(grid) -> dict[str, str]:
        return {label: cell.styleSheet() for label, cell in grid._cells.items()}

    def opened(state: str) -> RangeGridWidget:
        grid = RangeGridWidget()
        qtbot.addWidget(grid)
        if state != "new":
            grid.set_matrix(range_matrix(), view="profit")
        if state == "cleared":
            grid.set_matrix_clear()
        return grid

    switch_theme_like_the_app(start)
    live = {state: opened(state) for state in ("new", "drawn", "cleared")}
    legend = live["drawn"].legend.text()

    for target in (other, start, start):
        switch_theme_like_the_app(target)
        for state, grid in live.items():
            assert styles(grid) == styles(opened(state)), f"{start} -> {target}: the {state} grid is stale"
            faint = {
                label: (cell._ink, cell._ground)
                for label, cell in grid._cells.items()
                if contrast_ratio(cell._ink, cell._ground) < TEXT_MIN
            }
            assert not faint, f"{target}: the {state} grid has labels under {TEXT_MIN}:1: {faint}"
        assert (live["drawn"]._view, live["drawn"].legend.text()) == ("profit", legend)
