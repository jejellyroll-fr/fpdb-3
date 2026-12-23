"""A folded section's summary reads on the theme it is drawn on (#1126 follow-up).

``CollapsibleSection`` writes its summary label's colour into a stylesheet, and it
wrote the dark theme's caption grey (``#a0aec0``) as a literal: no palette lookup,
so a light theme got a caption measured at 1.9:1 against that theme's own surface
-- below the 4.5:1 a body-size text needs, and below even the 3:1 a large one
would. Every landing page that folds its advanced fields uses this widget, so the
"what is set" line that a folded section exists to keep readable was the least
readable text on the page.

The two bundled themes name their own muted ink, and :mod:`fpdb_3_legacy.color_contrast`
already holds that pair against ``window``:

    dark_teal   muted_text #cacaca on window #31363b   7.44:1
    light_blue  muted_text #636363 on window #e6e6e6   4.81:1

so the fix is to read it, through :func:`~fpdb_3_legacy.color_contrast.theme_ink`
like the captions beside it. What is pinned here: the ink follows the theme instead
of a literal, on a section already open as on a new one (#1335), it reaches the
contrast floor in both themes, and a caller that already holds a palette
(``labelled_field``'s style) can still pass one.
"""

from __future__ import annotations

import re

import pytest
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.responsive_layout import CollapsibleSection
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = pytest.mark.qt

#: The two themes every visual review compares (#950): one dark, one light, both shipped.
THEMES = ("dark_teal.xml", "light_blue.xml")

#: What a caption at body size needs against the surface it sits on: WCAG 1.4.3.
CONTRAST_MIN = color_contrast.TEXT_MIN

COLOUR = re.compile(r"color:\s*(#[0-9a-fA-F]{3,8})")


@pytest.fixture
def themed():
    """The application on each bundled theme in turn, put back as it was found.

    A theme is global -- :mod:`tests.helpers.qt_application_state` records what a
    switch writes -- so the restore is the fixture's, not this file's.
    """
    with application_state():
        yield ThemeManager()


def _summary_ink(section: CollapsibleSection) -> str:
    """The colour the section paints its summary with, read off its stylesheet."""
    style = section._summary.styleSheet()
    match = COLOUR.search(style)
    assert match, f"the summary carries no colour: {style!r}"
    return match.group(1)


@pytest.mark.parametrize("theme", THEMES)
def test_the_summary_ink_is_the_themes_and_reaches_the_floor(themed, theme) -> None:
    """The caption is drawn in the palette's muted ink, and it is readable there."""
    themed.set_qt_material_theme(theme, QApplication.instance())
    palette = themed.get_legacy_palette()

    section = CollapsibleSection("More filters")

    ink = _summary_ink(section)
    assert ink == color_contrast.theme_ink(palette, "muted_text")
    # Every pane a section is laid into, not the window alone: light_blue's raw
    # muted_text is 4.42:1 on its darkest pane.
    for role in color_contrast.PANE_GROUND_ROLES:
        measured = color_contrast.contrast_ratio(ink, palette[role])
        assert measured >= CONTRAST_MIN, (
            f"{theme}: the summary ink {ink} is {measured:.2f}:1 on the theme's {role} "
            f"{palette[role]}, under the {CONTRAST_MIN}:1 floor"
        )


def test_the_two_bundled_themes_do_not_share_one_literal(themed) -> None:
    """The defect was one literal for both themes; the ink must follow the theme."""
    inks = {}
    for theme in THEMES:
        themed.set_qt_material_theme(theme, QApplication.instance())
        inks[theme] = _summary_ink(CollapsibleSection("More filters"))

    assert inks["dark_teal.xml"] != inks["light_blue.xml"], inks


def test_a_caller_that_holds_a_palette_can_still_pass_one() -> None:
    """``labelled_field``'s callers already carry a palette; this keeps that route open."""
    section = CollapsibleSection("More filters", muted="#123456")

    assert _summary_ink(section) == "#123456"


@pytest.mark.parametrize("start", THEMES)
def test_a_live_section_follows_the_theme_there_and_back(themed, qtbot, start) -> None:
    """#1335: the same instance, switched as the application switches it.

    Reading the palette at build time fixed a section opened under a theme, not one
    already open when the theme changes: it kept 2.03:1 going dark and 1.31:1 going
    light.
    """
    other = next(theme for theme in THEMES if theme != start)
    switch_theme_like_the_app(start)
    section = CollapsibleSection("More filters", expanded=False)
    qtbot.addWidget(section)
    section.set_summary("2 set")
    built = section._summary.styleSheet()

    for target in (other, start, other, other):
        switch_theme_like_the_app(target)
        palette = themed.get_legacy_palette()
        ink = _summary_ink(section)
        measured = color_contrast.contrast_ratio(ink, palette["window"])
        assert ink == color_contrast.theme_ink(palette, "muted_text")
        assert measured >= CONTRAST_MIN, f"{start} -> {target}: {ink} on {palette['window']} = {measured:.2f}:1"
        assert (section.summary(), section.is_expanded()) == ("2 set", False)
        if target == start:
            assert section._summary.styleSheet() == built


@pytest.mark.usefixtures("themed")
def test_an_explicit_ink_survives_a_theme_switch(qtbot) -> None:
    """A caller that names its colour owns it: the theme does not overwrite it."""
    section = CollapsibleSection("More filters", muted="#123456")
    qtbot.addWidget(section)

    for theme in THEMES:
        switch_theme_like_the_app(theme)
        assert _summary_ink(section) == "#123456"
