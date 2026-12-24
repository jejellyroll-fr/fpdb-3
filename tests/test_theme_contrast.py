"""Graph, stats and filter colours follow the theme and read on it (#712).

The graph, stats and hands surfaces were a fixed ``#222b32``. That only matched
``dark_teal``: grey on every other dark theme, and dark under a light theme
whose text and grid are dark too. The filter sidebar hardcoded its greys the
same way, and wrote headings in the raw accent, yellow on near-white under
``light_amber``.

#945 checks every pair of the palette that carries information, on every
built-in theme: text on selection and table headers, secondary text, money
colours, graph lines and focus indicators (``color_contrast.theme_contrast_pairs``).
"""

from __future__ import annotations

import importlib.util
import os
import re
from pathlib import Path

import pytest

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.ThemeManager import ThemeManager

# The Qt test below restyles the whole application, once per theme.
pytestmark = pytest.mark.usefixtures("collected_widgets")

# WCAG AA for normal-size text: the filter headings are 11px bold.
MIN_TEXT_RATIO = 4.5

BUNDLED_THEMES_DIR = Path(__file__).resolve().parent.parent / "fpdb_3_legacy" / "themes"


def _stock_themes() -> list[str]:
    """qt_material's own themes, found without importing it (it wants PySide6 first)."""
    spec = importlib.util.find_spec("qt_material")
    if spec is None or spec.origin is None:
        return []
    return sorted(path.name for path in (Path(spec.origin).parent / "themes").glob("*.xml"))


def _all_themes() -> list[str]:
    bundled = sorted(str(path) for path in BUNDLED_THEMES_DIR.glob("*.xml"))
    return _stock_themes() + bundled


# ---------------------------------------------------------------------------
# contrast helpers
# ---------------------------------------------------------------------------
def test_contrast_ratio_spans_one_to_twenty_one():
    assert ThemeManager.contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0)
    assert ThemeManager.contrast_ratio("#ffffff", "#000000") == pytest.approx(21.0)
    assert ThemeManager.contrast_ratio("#777777", "#777777") == pytest.approx(1.0)


def test_a_readable_accent_is_kept_as_is():
    assert ThemeManager._readable_accent("#34d399", "#0f172a") == "#34d399"


def test_a_yellow_accent_is_darkened_on_a_light_background():
    shade = ThemeManager._readable_accent("#fff64f", "#f4f4f4")

    assert ThemeManager.contrast_ratio(shade, "#f4f4f4") >= MIN_TEXT_RATIO
    red, green, blue = ThemeManager._rgb(shade)
    assert red > blue and green > blue, f"{shade} is no longer a yellow"


def test_a_dark_accent_is_lightened_on_a_dark_background():
    shade = ThemeManager._readable_accent("#1a237e", "#202020")

    assert ThemeManager.contrast_ratio(shade, "#202020") >= MIN_TEXT_RATIO
    assert ThemeManager._relative_luminance(shade) > ThemeManager._relative_luminance("#1a237e")


def test_text_is_chosen_by_contrast_not_by_lightness():
    """Amber is lighter than mid-grey: white on it read 1.1:1, black reads."""
    assert color_contrast.text_on("#ffc107") == "#101820"
    assert color_contrast.text_on("#1a237e") == "#f8fafc"


def test_text_on_two_backgrounds_reads_on_both():
    grounds = ("#ffc107", "#ffd54f")  # a header and its hover tone
    text = color_contrast.text_on(grounds)

    assert all(color_contrast.contrast_ratio(text, ground) >= MIN_TEXT_RATIO for ground in grounds)


def test_where_no_text_reads_the_best_one_is_given():
    """Mid purple: black is 4.3:1 on one, white on the other; the theme tones the header instead."""
    grounds = ("#9d55a8", "#c27ccd")
    text = color_contrast.text_on(grounds)

    worst = min(color_contrast.contrast_ratio(text, ground) for ground in grounds)
    assert worst == max(
        min(color_contrast.contrast_ratio(candidate, ground) for ground in grounds)
        for candidate in ("#ffffff", "#000000")
    )


def test_a_colour_is_made_to_read_on_every_background_given():
    shade = color_contrast.readable_on("#9e9e9e", ("#ffffff", "#ececec", "#f4f4f4"))

    assert min(color_contrast.contrast_ratio(shade, ground) for ground in ("#ffffff", "#ececec")) >= MIN_TEXT_RATIO


def test_a_graphic_only_needs_three_to_one():
    shade = color_contrast.readable_on("#4dd0e1", "#ffffff", color_contrast.GRAPHIC_MIN)

    assert color_contrast.GRAPHIC_MIN <= color_contrast.contrast_ratio(shade, "#ffffff") < MIN_TEXT_RATIO


def test_a_failing_pair_is_named_with_its_ratio():
    pairs = [
        color_contrast.ContrastPair("highlighted_text on selection", "#ffffff", "#ffc107", 4.5),
        color_contrast.ContrastPair("text on base", "#000000", "#ffffff", 4.5),
    ]

    assert color_contrast.contrast_failures(pairs) == [
        "highlighted_text on selection: #ffffff on #ffc107 is 1.63:1, needs 4.5:1"
    ]


def test_not_a_hex_colour_is_left_alone():
    assert color_contrast.readable_on("transparent", "#ffffff") == "transparent"
    with pytest.raises(ValueError, match="Not a #RRGGBB colour"):
        color_contrast.rgb("#fff")


# ---------------------------------------------------------------------------
# every theme, applied for real
# ---------------------------------------------------------------------------
@pytest.mark.qt
@pytest.mark.parametrize("theme", _all_themes(), ids=lambda theme: Path(theme).stem)
def test_surfaces_follow_the_theme_and_read(theme):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import qt_material

    qt_material.apply_stylesheet(app, theme=theme)
    manager = ThemeManager()
    palette = manager.get_legacy_palette()
    graph = manager.get_theme_colors()

    failures = color_contrast.contrast_failures(color_contrast.theme_contrast_pairs(palette, graph))
    assert not failures, "\n".join(failures)

    for surface in ("surface", "surface_panel", "sidebar", "sidebar_panel"):
        assert manager._is_dark(palette[surface]) == manager._is_dark(palette["window"]), (
            f"{surface} {palette[surface]} is not on the same side as the window {palette['window']}"
        )
    assert manager.contrast_ratio(graph["foreground"], graph["background"]) >= MIN_TEXT_RATIO
    assert manager.contrast_ratio(palette["text"], palette["surface_panel"]) >= MIN_TEXT_RATIO
    assert manager.contrast_ratio(palette["accent_text"], palette["window"]) >= MIN_TEXT_RATIO

    app_stylesheet = manager.build_legacy_app_stylesheet()
    assert (
        manager._stylesheet_property(app_stylesheet, "QTabBar::tab:selected", "border-bottom-color")
        == (palette["accent_indicator"])
    )

    filters = manager.build_filter_stylesheet()
    heading = manager._stylesheet_property(filters, "QLabel#filterTitle", "color")
    assert heading is not None
    assert manager.contrast_ratio(heading, palette["sidebar"]) >= MIN_TEXT_RATIO

    # The marks of the hands tables are pictures: one for the rows, one for the selection (#1151).
    from fpdb_3_legacy.annotation_cell import mark_inks
    from fpdb_3_legacy.cell_colors import row_grounds
    from fpdb_3_legacy.GuiHandViewer import ROW_TINT

    for grounds in (row_grounds(palette, ROW_TINT), (palette["selection"],)):
        for name, ink in vars(mark_inks(palette, grounds)).items():
            least = MIN_TEXT_RATIO if name == "more" else color_contrast.GRAPHIC_MIN
            for ground in grounds:
                assert manager.contrast_ratio(ink, ground) >= least, f"annotation mark {name}: {ink} on {ground}"

    # Ring Player Stats has a stylesheet of its own, over the application's.
    from fpdb_3_legacy.ring_stats.styles import get_modern_qss

    ring_stats = get_modern_qss()
    for selector in ("QHeaderView::section:hover", "QPushButton:hover", "QPushButton:pressed"):
        rule = ring_stats.partition(f"{selector} {{")[2].partition("}")[0]
        colors = dict(re.findall(r"([\w-]+):\s*(#[0-9a-fA-F]{6})", rule))
        ground, ink = colors["background-color"], colors["color"]
        assert manager.contrast_ratio(ink, ground) >= MIN_TEXT_RATIO, f"{selector}: {ink} on {ground}"

    # Its tabs are transparent: they are read on the window.
    rule = ring_stats.partition("QTabBar::tab:selected {")[2].partition("}")[0]
    label, underline = re.findall(r"#[0-9a-fA-F]{6}", rule)
    assert manager.contrast_ratio(label, palette["window"]) >= MIN_TEXT_RATIO, f"selected tab: {label}"
    assert manager.contrast_ratio(underline, palette["window"]) >= color_contrast.GRAPHIC_MIN, f"tab line: {underline}"
