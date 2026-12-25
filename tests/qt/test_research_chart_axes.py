"""The research charts' axes read on their plot ground, and follow the theme (#1151).

pyqtgraph draws tick text, axis labels, axis lines and gridlines in its own grey,
``#969696``, whatever the theme. On the ground the two research charts plot on that
was 2.69:1 under ``light_blue`` and 4.57:1 under ``dark_teal``.

What is measured is the declared pair, the axis pens against the plot's background
brush, never sampled pixels: small text rasterises differently per platform (#1180).
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_query import QueryRow
from fpdb_3_legacy.color_contrast import GRAPHIC_MIN, TEXT_MIN, contrast_ratio, readable_on
from fpdb_3_legacy.GuiResearchDistributions import DistributionChartWidget
from fpdb_3_legacy.GuiResearchHandStrength import HandStrengthChartWidget
from fpdb_3_legacy.hand_state_composition import CategoryCount, Composition
from fpdb_3_legacy.research_distributions import build_distribution
from fpdb_3_legacy.research_hand_strength import build_hand_strength
from fpdb_3_legacy.ThemeManager import BUNDLED_THEMES_DIR, ThemeManager
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = pytest.mark.qt

DARK, LIGHT = "dark_teal.xml", "light_blue.xml"
LABEL_COLOUR = re.compile(r"(?<!-)color:\s*(#[0-9a-fA-F]{6})")


@pytest.fixture(autouse=True)
def _restored_application():
    with application_state():
        yield


def _distribution() -> DistributionChartWidget:
    chart = DistributionChartWidget()
    rows = [QueryRow({"response": response}, 3, 0, 3, "count") for response in ("fold", "call")]
    result = SimpleNamespace(rows=rows, compiled=SimpleNamespace(metric="opportunities"))
    chart.set_series(build_distribution(result, "response"))
    return chart


def _hand_strength() -> HandStrengthChartWidget:
    chart = HandStrengthChartWidget()
    composition = Composition(
        dimension="draw",
        label="Draw",
        total=10,
        classified=6,
        unclassified=4,
        rows=(CategoryCount("flush_draw", "flush draw", 3, 5000, False),),
        kind="multi",
        min_sample=2,
    )
    chart.set_distribution(build_hand_strength(composition))
    return chart


#: Each chart empty and with data on screen: a panel is themed before its query returns.
CHARTS = pytest.mark.parametrize(
    "build",
    [DistributionChartWidget, _distribution, HandStrengthChartWidget, _hand_strength],
    ids=["distribution-empty", "distribution", "hand-strength-empty", "hand-strength"],
)


def _axis_colours(plot) -> dict[str, tuple[str, str, str]]:
    """Per axis: the tick text, the label as its HTML writes it, and the line."""
    colours = {}
    for name in ("left", "bottom"):
        axis = plot.getAxis(name)
        label = LABEL_COLOUR.search(axis.labelString())
        assert label, f"the {name} axis label names no colour: {axis.labelString()}"
        colours[name] = (axis.textPen().color().name(), label.group(1).lower(), axis.pen().color().name())
    return colours


def _assert_axes_follow_the_theme(plot) -> None:
    manager = ThemeManager()
    palette = manager.get_legacy_palette()
    ground = plot.backgroundBrush().color().name()
    assert ground == palette["sidebar"].lower(), "the plot keeps another theme's ground"

    foreground = manager.get_theme_colors()["foreground"].lower()
    for name, (ticks, label, line) in _axis_colours(plot).items():
        for part, colour in (("tick text", ticks), ("label", label)):
            ratio = contrast_ratio(colour, ground)
            assert ratio >= TEXT_MIN, f"{name} {part}: {colour} on {ground} is {ratio:.2f}:1"
            # The default grey passes the floor on dark_teal: the ratio alone would accept it.
            assert colour == foreground, f"{name} {part}: {colour} is not the theme's {foreground}"
        ratio = contrast_ratio(line, ground)
        assert ratio >= GRAPHIC_MIN, f"{name} line: {line} on {ground} is {ratio:.2f}:1"
        # Each theme's line passes 3:1 on the other's ground: a stale one needs naming too.
        expected = readable_on(palette["border"], ground, GRAPHIC_MIN).lower()
        assert line == expected, f"{name} line: {line} is not the theme's {expected}"


@pytest.mark.parametrize("theme", [DARK, LIGHT])
@CHARTS
def test_the_axes_read_under_the_theme_the_chart_is_opened_in(qtbot, build, theme) -> None:
    switch_theme_like_the_app(theme)
    chart = build()
    qtbot.addWidget(chart)

    _assert_axes_follow_the_theme(chart.plot)


@pytest.mark.parametrize(("start", "other"), [(DARK, LIGHT), (LIGHT, DARK)])
@CHARTS
def test_the_axes_follow_a_live_switch_and_back(qtbot, build, start, other) -> None:
    switch_theme_like_the_app(start)
    chart = build()
    qtbot.addWidget(chart)
    chart.plot.setRange(xRange=(0, 40), yRange=(0, 40), padding=0)  # The reader zoomed in.

    def shown():
        axes = {name: chart.plot.getAxis(name) for name in ("left", "bottom")}
        return chart.plot.viewRange(), {name: (axis.labelText, axis._tickLevels) for name, axis in axes.items()}

    before = shown()
    for target in (other, start):
        switch_theme_like_the_app(target)
        _assert_axes_follow_the_theme(chart.plot)
        assert shown() == before, "the switch moved the view or changed what the axes say"


@pytest.mark.parametrize("theme", sorted(path.name for path in BUNDLED_THEMES_DIR.glob("*.xml")))
def test_the_axes_read_under_every_bundled_theme(qtbot, theme) -> None:
    chart = _distribution()
    qtbot.addWidget(chart)
    switch_theme_like_the_app(theme)

    _assert_axes_follow_the_theme(chart.plot)
