"""Filter sidebar density (#951)."""

from __future__ import annotations

import re

import pytest

from fpdb_3_legacy.filter_density import DEFAULT_DENSITY, DENSITIES, metrics_for, normalize_density
from fpdb_3_legacy.ThemeManager import ThemeManager


def test_unknown_values_fall_back_to_the_default() -> None:
    assert normalize_density("roomy") == DEFAULT_DENSITY
    assert normalize_density(None) == DEFAULT_DENSITY
    assert normalize_density(3) == DEFAULT_DENSITY
    assert all(normalize_density(d) == d for d in DENSITIES)


def test_control_heights_follow_the_spec_and_grow_with_density() -> None:
    heights = [metrics_for(d).control_height for d in DENSITIES]
    assert 28 <= heights[0] <= 32  # compact: 28-32 logical px
    assert heights == sorted(heights) and len(set(heights)) == 3
    spacing = [metrics_for(d).spacing for d in DENSITIES]
    assert spacing == sorted(spacing)


@pytest.mark.parametrize("density", DENSITIES)
def test_the_stylesheet_uses_the_density_metrics(density: str) -> None:
    metrics = metrics_for(density)
    css = ThemeManager().build_filter_stylesheet(density)
    assert f"min-height: {metrics.button_height}px" in css
    assert f"min-height: {metrics.item_height}px" in css
    assert f"padding: {metrics.control_padding}" in css
    assert f"padding: {metrics.row_padding}" in css


def test_density_changes_only_geometry_not_colours() -> None:
    manager = ThemeManager()
    strip = re.compile(r"(min-height|padding):[^;]*;")
    assert strip.sub("", manager.build_filter_stylesheet("compact")) == strip.sub(
        "", manager.build_filter_stylesheet("comfortable")
    )
