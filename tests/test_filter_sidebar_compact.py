"""The shared filter sidebar stays compact (#951)."""

from __future__ import annotations

import re

from fpdb_3_legacy.ThemeManager import ThemeManager


def _rule(css: str, selector: str) -> str:
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert match is not None, selector
    return match.group(1)


def test_sections_are_flat_not_framed_cards() -> None:
    css = ThemeManager().build_filter_stylesheet()
    group = _rule(css, "QGroupBox")
    assert "border: none" in group
    assert "border-radius: 0" in group
    assert "transparent" in group


def test_controls_are_compact() -> None:
    css = ThemeManager().build_filter_stylesheet()
    combo = _rule(css, "QComboBox, QDateEdit, QSpinBox, QLineEdit")
    height = int(re.search(r"min-height:\s*(\d+)px", combo).group(1))
    assert height <= 28
    checkbox = _rule(css, "QCheckBox, QRadioButton")
    assert "padding: 1px 4px" in checkbox
