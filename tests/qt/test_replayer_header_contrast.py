"""The replayer's canvas title reads on the theme it is drawn on (#1175).

The canvas ground follows the theme -- ``_replayer_background_color`` is the
palette's ``surface`` on a light theme -- but the title painted straight onto
that ground was a literal near-white, ``#eef3f7``. On ``light_blue`` that measured
**(238, 243, 247) on (239, 239, 239) = 1.03:1**: the hand's name and site were
invisible, and no test looked at the pixels, so nothing reported it.

Four other white texts in the same file are *not* this defect: each sits on a
panel the code paints itself in a fixed dark colour (``#1b252b``, ``#171d22``,
``QColor(20, 29, 34, 225)``, ``QColor(18, 25, 29, 230)``), so white is right there
in both themes and those literals stay.

What is pinned here, measured off the rendered canvas rather than read off the
source: the title ink follows the theme, it reaches the WCAG floor against the
ground it is actually drawn on in both bundled themes, and the two themes do not
share one literal.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"
CASH_HAND = "holdem/cash_nl_6max.txt"

#: The two themes every visual review compares (#950): one dark, one light, both shipped.
THEMES = ("dark_teal.xml", "light_blue.xml")

#: What a title at body size needs against the ground it sits on: WCAG 1.4.3.
CONTRAST_MIN = color_contrast.TEXT_MIN

#: The title strip _draw_header paints into: QRectF(28, 18, width - 56, 28).
STRIP_TOP = 18
STRIP_HEIGHT = 28
STRIP_LEFT = 28


def _hex(image: QImage, x: int, y: int) -> str:
    """The pixel at (x, y) as a #rrggbb string, so color_contrast can read it."""
    colour = image.pixelColor(x, y)
    return f"#{colour.red():02x}{colour.green():02x}{colour.blue():02x}"


def _title_strip(image: QImage) -> list[str]:
    """Every pixel of the title strip, as #rrggbb strings."""
    right = image.width() - STRIP_LEFT
    return [
        _hex(image, x, y)
        for y in range(STRIP_TOP, min(STRIP_TOP + STRIP_HEIGHT, image.height()))
        for x in range(STRIP_LEFT, max(STRIP_LEFT, right))
    ]


def _ground_and_ink(strip: list[str]) -> tuple[str, str]:
    """The ground (the commonest colour) and the ink furthest from it in contrast.

    Antialiasing means only the core of a glyph reaches the full ink, so the ink
    is the pixel with the *best* contrast against the ground, not an average.
    """
    ground = Counter(strip).most_common(1)[0][0]
    ink = max(strip, key=lambda pixel: color_contrast.contrast_ratio(pixel, ground))
    return ground, ink


@pytest.fixture
def themed():
    """The application on each bundled theme in turn, put back as it was found."""
    with application_state():
        yield ThemeManager()


@pytest.fixture
def make_replayer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    """A real offscreen replayer on one imported hand, the way the other replay tests build it."""

    def build() -> GuiReplayer:
        source = FIXTURES / CASH_HAND
        copy = tmp_path / "cash_nl_6max.txt"
        copy.write_bytes(source.read_bytes())
        importer.addImportFile(str(copy), "PokerStars")
        importer.runImport()
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT MAX(id) FROM Hands")
        hand_id = int(cursor.fetchone()[0])
        widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        return widget

    yield build


@pytest.mark.parametrize("theme", THEMES)
def test_the_canvas_title_is_readable_on_its_own_ground(themed, make_replayer, theme) -> None:
    """Measured off the rendered canvas: the title ink clears the floor on its ground."""
    themed.set_qt_material_theme(theme, QApplication.instance())
    replayer = make_replayer()
    replayer.resize(1400, 900)
    replayer.canvas.repaint()

    image = replayer.canvas.grab().toImage()
    ground, ink = _ground_and_ink(_title_strip(image))
    measured = color_contrast.contrast_ratio(ink, ground)

    assert measured >= CONTRAST_MIN, (
        f"{theme}: the canvas title ink {ink} is {measured:.2f}:1 on the ground {ground} it is "
        f"painted on, under the {CONTRAST_MIN}:1 floor -- the title is not readable"
    )


@pytest.mark.parametrize("theme", THEMES)
def test_the_title_ink_is_the_themes_and_clears_the_floor(themed, make_replayer, theme) -> None:
    """The ink the header paints with, against the ground it is painted on.

    The replayer resolves one ink for its whole widget: the palette's ``text`` on
    a light theme, and the near-white it has always used on a dark one. This pins
    that rule rather than inventing a new one -- changing the dark ink would
    repaint the entire replayer, which is not this issue -- and checks the pair
    against the floor in both themes.
    """
    themed.set_qt_material_theme(theme, QApplication.instance())
    palette = themed.get_legacy_palette()
    replayer = make_replayer()

    dark = GuiReplayer._is_dark_color(palette.get("window", "#20262b"))
    expected = "#eef3f7" if dark else palette["text"]
    assert replayer._replayer_text_color == expected

    measured = color_contrast.contrast_ratio(replayer._replayer_text_color, replayer._replayer_background_color)
    assert measured >= CONTRAST_MIN, (
        f"{theme}: the title ink {replayer._replayer_text_color} is {measured:.2f}:1 on the canvas "
        f"ground {replayer._replayer_background_color}, under the {CONTRAST_MIN}:1 floor"
    )


def test_the_two_bundled_themes_do_not_share_one_literal(themed, make_replayer) -> None:
    """The defect was one literal for both themes; the ink must follow the theme."""
    inks = {}
    for theme in THEMES:
        themed.set_qt_material_theme(theme, QApplication.instance())
        replayer = make_replayer()
        inks[theme] = replayer._replayer_text_color
        replayer.close()

    assert inks["dark_teal.xml"] != inks["light_blue.xml"], inks
