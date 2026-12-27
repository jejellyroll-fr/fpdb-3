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
    if rect is None:
        expected = "presetActions is missing or hidden"
    elif rect[2] == 0 or rect[3] == 0:
        expected = "presetActions has no usable area"
    else:
        expected = "presetActions is outside the viewport"
    assert problems == [expected], (rect, problems)


def test_preset_actions_5184_rectangles():
    """Compare every boundary case against Qt and separate integer bounds."""
    import json
    import os
    from collections import Counter
    from itertools import product
    from pathlib import Path

    from PySide6.QtCore import QRect

    xs = (-1, 0, 1, 267, 268, 269, 299, 300, 301)
    ys = (-1, 0, 1, 595, 596, 597, 619, 620, 621)
    widths = (0, 1, 2, 31, 32, 33, 300, 301)
    heights = (0, 1, 2, 23, 24, 25, 620, 621)
    canvas = QRect(0, 0, 300, 620)
    keys = list(product(xs, ys, widths, heights))
    assert len(keys) == len(set(keys)) == 5184
    rows = []
    counts = Counter()
    failures = []
    for x, y, w, h in keys:
        box = [x, y, w, h]
        rect = QRect(*box)
        qt_ok = rect.isValid() and canvas.contains(rect)
        bounds_ok = w > 0 and h > 0 and 0 <= x <= 300 - w and 0 <= y <= 620 - h
        assert qt_ok == bounds_ok, box
        sample = observation(box.copy())
        assert sample["viewport"] == [300, 620]
        assert sample["controls"] == [{"name": "presetActions", "rect": box}]
        errors = viewport_problems(sample)
        assert isinstance(errors, list), (box, errors)
        accepted = not errors
        named = any("presetActions" in error for error in errors)
        kind = "valid" if qt_ok else ("no_area" if not rect.isValid() else "overflow")
        counts[kind] += 1
        if accepted and not qt_ok:
            counts["invalid_accepted"] += 1
        if not accepted and qt_ok:
            counts["valid_rejected"] += 1
        if not accepted and not qt_ok and not named:
            counts["wrong_diagnostic"] += 1
        passed = accepted == qt_ok and (accepted or named)
        row = dict(rect=box, qt=qt_ok, bounds=bounds_ok, accepted=accepted,
                   kind=kind, errors=errors, passed=passed)
        rows.append(row)
        if not passed:
            failures.append(row)
    target = os.environ.get("FPDB_1710_GRID_JSONL")
    if target:
        with Path(target).open("x", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, sort_keys=True) + "\n")
    assert len(rows) == 5184
    assert (counts["valid"], counts["overflow"], counts["no_area"]) == (576, 3393, 1215)
    print("P2-D", len(rows), dict(counts), "failures", len(failures))
    assert not failures, (len(failures), failures[:5])
