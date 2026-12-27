"""Regression cases for fpdb-3 #1710, head 3efe1111.

Run from the root of a checkout with the project's Qt test dependencies:
QT_QPA_PLATFORM=offscreen python -m pytest -o addopts= -q /path/to/test_1710_preset_visibility.py

These cases target the geometry validator in isolation. They do not load FPDB
reports or read any player data. The sidebar is expanded in every case.
"""

from __future__ import annotations

import pytest

from tools.report_screens import viewport_problems

pytestmark = pytest.mark.qt


def observation(rect):
    """Match viewport_observation, which records only visible widgets."""
    return {
        "view": "hand viewer",
        "requested": [1024, 768, 320],
        "actual": [1024, 768, 320],
        "viewport": [300, 620],
        "content": [300, 940],
        "horizontal_range": [0, 0],
        "horizontal_visible": False,
        "vertical_range": [0, 320],
        "controls": [] if rect is None else [{"name": "presetActions", "rect": rect}],
        "advanced_controls": [{"name": "potMinBB", "rect": [10, 800, 100, 25]}],
        "footer_visible": True,
        "footer_rect": [0, 698, 320, 70],
    }


def test_exact_right_edge_and_vertical_scrolling_are_allowed():
    assert viewport_problems(observation([268, 12, 32, 24])) == []


@pytest.mark.parametrize(
    "rect",
    [
        pytest.param([269, 12, 32, 24], id="right-edge-overflow"),
        pytest.param([268, 597, 32, 24], id="bottom-edge-overflow"),
        pytest.param(None, id="hidden-or-missing"),
        pytest.param([268, 12, 0, 24], id="zero-width"),
        pytest.param([268, 12, 32, 0], id="zero-height"),
    ],
)
def test_inaccessible_preset_actions_must_be_reported(rect):
    problems = viewport_problems(observation(rect))
    assert any("presetActions" in problem for problem in problems), (rect, problems)
