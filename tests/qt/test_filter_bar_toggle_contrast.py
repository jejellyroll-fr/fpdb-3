"""The way in and out of the filter sidebar, readable on whatever a report paints (#1124).

The toggle lives in the applied-filter bar, and the bar sits at the top of a report's
results pane. Three of those panes -- the two graph viewers and the Session Viewer -- paint
themselves with the graph canvas' colour rather than the theme's surface, and the bar,
painting nothing of its own, showed theirs: on a light theme the theme's ink then landed on
a near-black band, measured at 2.2:1 on the ring Graph Viewer. A batch screenshot spares the
other two only because it hands every screen the same colours dict and its first capture
rewrites it, so nothing here is judged from a batch.

Two things are pinned:

* the bar paints its own ground and the toggle is drawn as a button, so its ink is the
  theme's text on the theme's input -- a pair :mod:`fpdb_3_legacy.color_contrast` already
  holds at 4.5:1 -- instead of the text Qt hands a bare tool button;
* what a reader sees agrees with that: the band behind the toggle is the theme's surface,
  in both bundled themes, on the ring Graph Viewer where the defect was reported, and the
  canvas beside it still paints the graph's own colour.
"""

from __future__ import annotations

import re

import pytest
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QFrame, QToolButton, QVBoxLayout

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.active_filter_bar import ActiveFilterBar
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

#: The two themes every visual review compares (#950): one dark, one light, both shipped.
THEMES = ("dark_teal.xml", "light_blue.xml")

#: The screen the issue was reported on, whose pane paints itself with the canvas colour.
REPORT = "graph viewer"

TOGGLE = "QToolButton#filterSidebarToggle"

#: What a control's own text needs against its ground: WCAG 1.4.11.
CONTRAST_MIN = color_contrast.GRAPHIC_MIN


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory):
    """One populated database for the module: the ring Graph Viewer loads it itself."""
    return build_corpus(tmp_path_factory.mktemp("toggle-contrast"))


@pytest.fixture
def themed():
    """The application on each bundled theme in turn, put back as it was found.

    A theme is global: qt_material writes the application's stylesheet, palette, style and
    font, and the padding of the stylesheet it installs grows the minimum size of every
    widget a later file measures. :func:`tests.helpers.qt_application_state.application_state`
    is what the report matrix uses around the same switch, for the same reason -- and it
    puts the application in place too, which a theme switch needs before it draws anything.
    """
    manager = ThemeManager()
    previous = manager.get_qt_material_theme()
    with application_state():
        try:
            yield manager
        finally:
            manager.set_qt_material_theme(previous, save=False)


def _declarations(stylesheet: str, selector: str) -> str:
    """The declaration block the theme's stylesheet gives ``selector``."""
    match = re.search(rf"(?<![\w-]){re.escape(selector)}\s*\{{(?P<body>.*?)\}}", stylesheet, flags=re.DOTALL)
    assert match is not None, f"the theme stylesheet has no rule for {selector}"
    return match.group("body")


def _colour(declarations: str, prop: str = "color") -> str:
    """The colour these declarations give ``prop``.

    Anchored on the property's own name: ``color`` must not be found inside
    ``background-color``, which comes first in the block.
    """
    match = re.search(rf"(?<![\w-]){re.escape(prop)}\s*:\s*(#[0-9a-fA-F]{{6}})", declarations)
    assert match is not None, f"no {prop} in {declarations.strip()!r}"
    return match.group(1).lower()


def _toggle_ink(manager: ThemeManager) -> str:
    """The colour the theme gives the toggle's label."""
    return _colour(_declarations(manager.build_legacy_app_stylesheet(), TOGGLE))


def _ground_of(widget) -> str:
    """The colour most of ``widget`` is painted with, read from its own pixels."""
    image = widget.grab().toImage()
    counts: dict[tuple[int, int, int], int] = {}
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            key = (pixel.red(), pixel.green(), pixel.blue())
            counts[key] = counts.get(key, 0) + 1
    red, green, blue = max(counts.items(), key=lambda item: item[1])[0]
    return f"#{red:02x}{green:02x}{blue:02x}"


def _chips_bar_on_a_pane(qtbot, manager: ThemeManager, theme: str) -> QFrame:
    """A results pane with an applied-filter bar on it, the way every report stacks them."""
    manager.set_qt_material_theme(theme, save=False)
    pane = QFrame()
    pane.setObjectName("graphSurface")  # the pane the ring Graph Viewer puts its bar on
    chips_bar = ActiveFilterBar()
    chips_bar.enable_sidebar_toggle(False)
    QVBoxLayout(pane).addWidget(chips_bar)
    qtbot.addWidget(pane)
    pane.resize(720, 90)
    pane.show()
    QApplication.processEvents()
    return pane


def _toggle_of(pane: QFrame) -> QToolButton:
    """The toggle the bar put on ``pane``."""
    toggle = pane.findChild(QToolButton, "filterSidebarToggle")
    assert toggle is not None, "the bar offers no way in or out of the sidebar"
    return toggle


@pytest.mark.parametrize("theme", THEMES)
def test_the_toggle_is_a_button_of_the_theme(themed, theme) -> None:
    """A field, a ring and an ink of its own, all four from the theme's palette.

    The ring is the two pixels every control of the filter sidebar carries (#1088), so the
    states that matter refill that same edge instead of changing how much of it there is:
    hover takes the accent indicator, focus makes it solid ink, and press inverts the pair.
    """
    themed.set_qt_material_theme(theme, save=False)
    palette = themed.get_legacy_palette()
    styles = themed.build_legacy_app_stylesheet()

    resting = _declarations(styles, TOGGLE)
    assert _colour(resting) == palette["text"]
    assert _colour(resting, "background-color") == palette["input"]
    assert _colour(_declarations(styles, f"{TOGGLE}:hover"), "border-color") == palette["accent_indicator"]
    assert _colour(_declarations(styles, f"{TOGGLE}:focus"), "border-color") == palette["text"]
    assert _colour(_declarations(styles, f"{TOGGLE}:pressed")) == palette["highlighted_text"]


@pytest.mark.parametrize("theme", THEMES)
def test_the_ink_is_the_theme_and_not_the_default_palette(themed, qtbot, theme) -> None:
    """The toggle follows the theme where the palette Qt hands it says something else.

    On dark_teal the theme's ink is white and a bare tool button's palette still says
    ``#555555``: a control that read the palette would be unreadable there and would name
    the same colour on both themes.
    """
    pane = _chips_bar_on_a_pane(qtbot, themed, theme)
    assert _toggle_of(pane).isVisible()
    themed_ink = themed.get_legacy_palette()["text"].lower()
    palette_ink = QApplication.palette().color(QPalette.ColorRole.ButtonText).name().lower()

    assert _toggle_ink(themed) == themed_ink
    if themed_ink != palette_ink:
        assert _toggle_ink(themed) != palette_ink, "the toggle took the default palette's text"


@pytest.mark.parametrize("theme", THEMES)
def test_the_bar_paints_the_theme_surface_not_its_pane(themed, qtbot, theme) -> None:
    """The band behind the toggle is the theme's, and the ink on it clears 3:1."""
    pane = _chips_bar_on_a_pane(qtbot, themed, theme)
    chips_bar = _toggle_of(pane).parentWidget()
    ground = _ground_of(chips_bar)
    ink = _toggle_ink(themed)

    assert ground == themed.get_legacy_palette()["surface"].lower(), "the bar took the ground of its pane"
    ratio = color_contrast.contrast_ratio(ink, ground)
    assert ratio >= CONTRAST_MIN, f"{theme}: the toggle reads {ratio:.2f}:1 on {ground}"


@pytest.mark.parametrize("theme", THEMES)
def test_the_ring_graph_viewer_shows_the_toggle_on_its_own_bar(corpus, themed, theme) -> None:
    """The screen the issue names, measured on the screen itself.

    This is the case that failed before the fix: the ring Graph Viewer painted its whole
    results pane with the canvas colour, the bar painted nothing, and the toggle read
    2.2:1 on the band it was left on. The canvas still paints itself; only the bar stopped
    borrowing its colour.
    """
    themed.set_qt_material_theme(theme, save=False)
    palette = themed.get_legacy_palette()
    assembly = screens.assemble(REPORT, corpus, chips=None)
    try:
        assembly.show(1280, 800)
        chips_bar = assembly.chips_bar
        toggle = chips_bar.findChild(QToolButton, "filterSidebarToggle")
        assert toggle is not None, "the ring Graph Viewer offers no way out of its sidebar"
        assert toggle.isVisible()

        ground = _ground_of(chips_bar)
        ratio = color_contrast.contrast_ratio(_toggle_ink(themed), ground)
        assert ground == palette["surface"].lower(), "the pane's own colour shows through the bar"
        assert ratio >= CONTRAST_MIN, f"{theme}: the toggle reads {ratio:.2f}:1 on {ground}"

        canvas = assembly.results()
        assert canvas is not None, "the ring Graph Viewer loaded no canvas"
        assert canvas.backgroundBrush().color().name().lower() == assembly.page.colors["background"].lower(), (
            "the canvas stopped painting the graph's own colour"
        )
    finally:
        screens.close(assembly)
