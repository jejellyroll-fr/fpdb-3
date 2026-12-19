"""WCAG contrast for the theme colours, without Qt (#945).

Theme colours are hand-picked or derived from a qt_material theme, and nothing
checked that text stayed readable on what it is drawn over: #712 left graphs and
stats tables dark under light themes, and the selection, table headers and
secondary text could fail the same way. This module holds:

* the WCAG 2.x arithmetic -- relative luminance and contrast ratio from sRGB hex;
* two ways to make a derived colour read: :func:`readable_on` keeps a colour's hue
  and moves it toward black or white until it reads on every background given,
  :func:`text_on` picks a near-white or near-black text for a background;
* :func:`theme_contrast_pairs`, the pairs of a theme palette that carry
  information, and :func:`contrast_failures`, which names each failing pair with
  its ratio. The theme test runs them on every built-in theme;
* :func:`theme_ink`, the theme's own text or muted ink moved only as far as the
  pane grounds require, for widgets that used to carry a hardcoded colour (#1151).

Targets: 4.5:1 for text (WCAG AA, normal size) and 3:1 for graph lines and
focus or selection indicators (WCAG 1.4.11, non-text contrast).

After an idea of thecrawler1's fork (``color_science.py``,
``tests/test_color_palette.py``); its palette is not adopted.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple

TEXT_MIN = 4.5
GRAPHIC_MIN = 3.0

#: Text candidates, preferred first: the near-white and near-black fpdb already
#: used, then pure white and black, which always reach 4.5:1 on one side.
_TEXT_CANDIDATES = (("#f8fafc", "#101820"), ("#ffffff", "#000000"))


def rgb(color: str) -> tuple[int, int, int]:
    """The red, green and blue of a ``#RRGGBB`` colour."""
    value = color.lstrip("#")
    if len(value) != 6:
        raise ValueError(f"Not a #RRGGBB colour: {color!r}")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def relative_luminance(color: str) -> float:
    """WCAG relative luminance of a ``#RRGGBB`` colour, from 0 (black) to 1 (white)."""
    linear = []
    for channel in rgb(color):
        c = channel / 255
        linear.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(first: str, second: str) -> float:
    """WCAG contrast ratio between two ``#RRGGBB`` colours, from 1 to 21."""
    light, dark = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _worst(color: str, backgrounds: Sequence[str]) -> float:
    return min(contrast_ratio(color, background) for background in backgrounds)


def readable_on(color: str, backgrounds: str | Sequence[str], min_ratio: float = TEXT_MIN) -> str:
    """``color`` itself if it reads on every background, else the nearest shade that does.

    The shade is mixed toward black on light backgrounds and toward white on dark
    ones, in twentieths, so the hue stays recognisable: a light theme's amber
    accent becomes a dark amber, not black. A colour that is not ``#RRGGBB`` is
    returned unchanged.
    """
    grounds = [backgrounds] if isinstance(backgrounds, str) else list(backgrounds)
    try:
        if not grounds or _worst(color, grounds) >= min_ratio:
            return color
        # Toward whichever of white and black stands out more on the first background.
        target = 255 if contrast_ratio("#ffffff", grounds[0]) > contrast_ratio("#000000", grounds[0]) else 0
        red, green, blue = rgb(color)
    except (ValueError, TypeError, AttributeError):
        return color
    shade = color
    for step in range(1, 21):
        weight = step / 20
        mixed = [round(channel + (target - channel) * weight) for channel in (red, green, blue)]
        shade = f"#{mixed[0]:02x}{mixed[1]:02x}{mixed[2]:02x}"
        if _worst(shade, grounds) >= min_ratio:
            break
    return shade


def text_on(backgrounds: str | Sequence[str], min_ratio: float = TEXT_MIN) -> str:
    """A near-white or near-black text that reads on every background given.

    It was chosen by the background's lightness alone, which picked white on
    mid-tone accents (amber, cyan, light green) where black reads and white does
    not. Now the better of the two by contrast; pure white or black if neither
    near tone reaches ``min_ratio``. On two mid-tone backgrounds nothing may reach
    it: the best of pure white and black is returned, and the caller tones the
    background instead (see the table header in ``ThemeManager``).
    """
    grounds = [backgrounds] if isinstance(backgrounds, str) else list(backgrounds)
    best = _TEXT_CANDIDATES[0][0]
    for candidates in _TEXT_CANDIDATES:
        best = max(candidates, key=lambda text: _worst(text, grounds))
        if _worst(best, grounds) >= min_ratio:
            return best
    return best


#: The margin above the WCAG floor a theme-derived ink aims at (#1151): small
#: rendered text antialiases and can measure under its declared pair, so a pair
#: sitting exactly on the floor reads under it once painted (measured in #1180
#: and #1197). Half a point keeps the declared pair clear of that drift.
INK_MARGIN = 0.5

#: The palette roles whose grounds a pane label can sit on (#1151): the window,
#: the panels and sidebars laid over it, and the base a scroll viewport paints.
PANE_GROUND_ROLES = ("window", "panel", "surface", "sidebar", "base")

#: The fallback ink per role when a palette lacks the key, the literals
#: ``ring_stats.styles`` has always assumed.
_ROLE_FALLBACKS = {"text": "#edf2f7", "muted_text": "#a0aec0"}


def theme_ink(palette: Mapping[str, str], role: str, min_ratio: float = TEXT_MIN + INK_MARGIN) -> str:
    """The theme's ``role`` ink, readable on every pane ground (#1151).

    Hardcoded inks ignored the theme and failed the floor on the light theme's
    grounds. The theme's own text and muted values carry the ink instead, and
    :func:`readable_on` moves them toward black or white only as far as the pane
    grounds require, so one widget reads on any pane it is laid into. A pure
    function of the palette: no Qt, no widget, renderer-independent.
    """
    grounds = [palette[key] for key in PANE_GROUND_ROLES if palette.get(key)]
    return readable_on(palette.get(role, _ROLE_FALLBACKS.get(role, "#edf2f7")), grounds, min_ratio=min_ratio)


class ContrastPair(NamedTuple):
    """A foreground drawn on a background, and the ratio it needs."""

    name: str
    foreground: str
    background: str
    minimum: float


def palette_pairs(
    palette: Mapping[str, str], pairs: Iterable[tuple[str, str, float]], prefix: str = ""
) -> list[ContrastPair]:
    """``(foreground key, background key, minimum)`` entries of ``palette`` as pairs."""
    return [
        ContrastPair(f"{prefix}{foreground} on {background}", palette[foreground], palette[background], minimum)
        for foreground, background, minimum in pairs
    ]


#: The palette pairs that carry information, as the app stylesheet draws them
#: (``ThemeManager.build_legacy_app_stylesheet``).
THEME_TEXT_PAIRS: tuple[tuple[str, str, float], ...] = (
    # Main and secondary text on the window, panels and tables.
    ("window_text", "window", TEXT_MIN),
    ("window_text", "app_header", TEXT_MIN),
    ("window_text", "panel", TEXT_MIN),
    ("window_text", "panel_alt", TEXT_MIN),
    ("window_text", "tooltip", TEXT_MIN),
    ("muted_text", "window", TEXT_MIN),
    ("muted_text", "app_header", TEXT_MIN),
    ("muted_text", "surface_panel", TEXT_MIN),
    ("muted_text", "sidebar", TEXT_MIN),
    ("text", "base", TEXT_MIN),
    ("text", "panel", TEXT_MIN),
    ("text", "panel_alt", TEXT_MIN),
    ("text", "surface_panel", TEXT_MIN),
    ("text", "input", TEXT_MIN),
    ("text", "input_hover", TEXT_MIN),
    ("accent_text", "window", TEXT_MIN),
    ("accent_text", "app_header", TEXT_MIN),
    # Text on the selection, a checked button, and the table header, hovered or not.
    ("highlighted_text", "selection", TEXT_MIN),
    ("highlighted_text", "accent", TEXT_MIN),
    ("table_header_text", "table_header", TEXT_MIN),
    ("table_header_text", "table_header_hover", TEXT_MIN),
    # Positive and negative money, drawn as text on the stats surfaces.
    ("graph_up", "surface_panel", TEXT_MIN),
    ("graph_down", "surface_panel", TEXT_MIN),
    # Focus and selection indicators: tab underline, hovered input, and the rule
    # between the table header and its rows.
    ("accent_indicator", "window", GRAPHIC_MIN),
    ("accent_indicator", "panel", GRAPHIC_MIN),
    ("accent_indicator", "input", GRAPHIC_MIN),
    ("accent_indicator", "base", GRAPHIC_MIN),
)

#: Graph colours (``ThemeManager.get_theme_colors``): the axis text, and each line.
GRAPH_PAIRS: tuple[tuple[str, str, float], ...] = (
    ("foreground", "background", TEXT_MIN),
    *(
        (line, "background", GRAPHIC_MIN)
        for line in ("line_up", "line_down", "line_showdown", "line_nonshowdown", "line_ev", "line_hands")
    ),
)


def theme_contrast_pairs(palette: Mapping[str, str], graph: Mapping[str, str]) -> list[ContrastPair]:
    """Every pair of a theme's palette and graph colours that must read."""
    return palette_pairs(palette, THEME_TEXT_PAIRS) + palette_pairs(graph, GRAPH_PAIRS, prefix="graph ")


def contrast_failures(pairs: Iterable[ContrastPair]) -> list[str]:
    """One line per pair below its minimum, with the ratio it has and the one it needs."""
    failures = []
    for pair in pairs:
        ratio = contrast_ratio(pair.foreground, pair.background)
        if ratio < pair.minimum:
            failures.append(
                f"{pair.name}: {pair.foreground} on {pair.background} is {ratio:.2f}:1, needs {pair.minimum:g}:1"
            )
    return failures
